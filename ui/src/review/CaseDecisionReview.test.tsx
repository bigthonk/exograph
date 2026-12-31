import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type {
  CaseCandidateProjection,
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
import { SessionContext } from '../app/session-context';
import { publishMemoryChange } from '../live/changes';
import { KeyboardContext } from '../keyboard/context';
import { appendResult, fakeApi, signedIn, WRITER } from '../compose/testing';
import { CHECKSUM, noteLoc, obsLine } from '../provenance/testing';
import { CaseList } from './CaseList';
import { caseSessionScopeKey, readCaseSession, resetCaseSession } from './caseSession';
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
const CHECKSUM_BUDGET = `sha256:${'4'.repeat(64)}`;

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
          category: 'decision',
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
          category: 'decision',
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
          category: 'decision',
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
          category: 'decision',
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
    'sources/budget.md': {
      loc: { vault: 'org', note: 'sources/budget.md', checksum: CHECKSUM_BUDGET },
      text: '# Budget\nVenue budget.',
      truncated: false,
    },
    ...overrides,
  };
}

function installFakeIntersectionObserver() {
  let callback: IntersectionObserverCallback | null = null;
  const observed = new Set<Element>();
  class FakeIO implements IntersectionObserver {
    readonly root = null;
    readonly rootMargin = '';
    readonly scrollMargin = '';
    readonly thresholds = [0.1];
    constructor(cb: IntersectionObserverCallback) {
      callback = cb;
    }
    observe(target: Element) {
      observed.add(target);
    }
    unobserve(target: Element) {
      observed.delete(target);
    }
    disconnect() {
      observed.clear();
    }
    takeRecords() {
      return [];
    }
  }
  vi.stubGlobal('IntersectionObserver', FakeIO);
  return {
    intersect(handles: string[], intersectionRatio = 0.5) {
      const entries: IntersectionObserverEntry[] = [];
      for (const el of observed) {
        const handle = (el as HTMLElement).dataset['caseCandidate'] ?? '';
        if (handles.includes(handle)) {
          entries.push({
            target: el,
            isIntersecting: true,
            intersectionRatio,
          } as IntersectionObserverEntry);
        }
      }
      act(() => {
        callback?.(entries, {} as IntersectionObserver);
      });
    },
  };
}

function setupCaseUi({
  url = '/review?vault=org&note=capacity.md&line=abcdef123456&correction=feedfacecafe',
  session = BEA,
  reads = defaultReads(),
  onRead,
  onRoute,
  cases,
}: {
  url?: string;
  session?: Session;
  reads?: Record<string, ReadResult>;
  onRead?: (note: string) => ReadResult | Error | Promise<ReadResult>;
  onRoute?: (route: string, args: unknown) => unknown;
  cases: Partial<CasesClient>;
}) {
  const submitCalls: CaseReviewRequest[] = [];
  const base = fakeApi(
    (route, args) => {
      if (onRoute) {
        const custom = onRoute(route, args);
        if (custom !== undefined) return custom;
      }
      if (route === 'review') return { items: [], total: 0, more: false };
      if (route === 'read') {
        const note = (args as { note?: string }).note ?? '';
        if (onRead) return onRead(note);
        const result = reads[note];
        if (!result) return new ApiError(404, 'not_found', `no note ${note}`);
        return result;
      }
      if (route === 'links') return { more: false, edges: [] };
      return new Error(`unexpected route ${route}`);
    },
    { sessions: true },
  );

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
  const router = createMemoryRouter(
    [
      { path: '/review', element: <ReviewPage /> },
      { path: '/inspect', element: <h1>Inspector</h1> },
    ],
    { initialEntries: ['/inspect', url] },
  );
  const rendered = render(
    <SessionContext.Provider
      value={{
        api,
        state: { status: 'ready', session },
        signIn: vi.fn(),
        signOut: vi.fn(),
        retry: vi.fn(),
      }}
    >
      <KeyboardContext.Provider
        value={{
          characterKeys: true,
          setCharacterKeys: vi.fn(),
          overlayOpen: false,
          openKeyboardMap: vi.fn(),
        }}
      >
        <RouterProvider router={router} />
      </KeyboardContext.Provider>
    </SessionContext.Provider>,
  );
  return { ...rendered, router, api, base, submitCalls, user: userEvent.setup() };
}

async function submitSeating(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByText(/Set out 80 chairs/);
  const card = within(document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement);
  await user.click(card.getByRole('button', { name: /Record judgment/ }));
  await user.click(card.getByRole('radio', { name: 'Revise' }));
  await user.click(card.getByRole('radio', { name: /Correction line/ }));
  await user.click(card.getByRole('button', { name: 'Review and confirm' }));
  await user.click(card.getByRole('button', { name: 'Confirm and save judgment' }));
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.localStorage.clear();
  resetCaseSession();
  resetImpactProgress();
});

describe('CaseDecisionReview inside CorrectionImpact', () => {
  it('shows original correction, intermediate evidence-path source lines and gaps; tracks viewport exposure separately from order and verdicts', async () => {
    const io = installFakeIntersectionObserver();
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

    // Finding #10: intermediate source line (seating.md L5 #^111111111111) appears distinctly from whole-note target!
    const ticketsCard = document.querySelector(
      `[data-case-candidate="${TICKETS_H}"]`,
    ) as HTMLElement;
    expect(ticketsCard).toHaveTextContent(
      /tickets\.md \(L5 #\^222222222222\) mentions seating\.md \(whole note\) → seating\.md \(L5 #\^111111111111\) mentions capacity\.md \(whole note\)/,
    );
    const seatingLinks = within(ticketsCard).getAllByRole('link', { name: 'seating.md' });
    expect(seatingLinks).toHaveLength(2);
    expect(seatingLinks[1]).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=seating.md&line=111111111111',
    );

    // Finding #4: before intersection, order is assigned for all 3 loaded cards, but ZERO are recorded as shown!
    const scopeKey = caseSessionScopeKey({ project: 'fair', scope: 'org', event: EVENT });
    expect(readCaseSession(callerKey(BEA), scopeKey).session.order).toEqual([
      SEATS_H,
      TICKETS_H,
      MUSIC_H,
    ]);
    expect(readCaseSession(callerKey(BEA), scopeKey).session.shown).toEqual([]);

    // Only the card intersecting the viewport becomes recorded as shown.
    io.intersect([SEATS_H]);
    expect(readCaseSession(callerKey(BEA), scopeKey).session.shown).toEqual([SEATS_H]);
    expect(screen.getByText(/Shown in this review: 1 of 3 loaded candidates/)).toBeInTheDocument();

    // Mark tickets inspected (personal browser progress): independent of service verdicts!
    await user.click(
      screen.getByRole('button', { name: 'Mark inspected: tickets.md, line 222222222222 (L5)' }),
    );
    expect(screen.getByText(/1 of 3 loaded inspected/)).toBeInTheDocument();
    expect(screen.getByText(/0 judged · 3 unreviewed/)).toBeInTheDocument();

    // Skip music: still unreviewed, never submits a verdict!
    await user.click(
      screen.getByRole('button', { name: 'Skip: music.md, line 444444444444 (L5)' }),
    );
    expect(screen.getByText(/0 judged · 3 unreviewed \(1 skipped\)/)).toBeInTheDocument();

    expect(submitCalls).toHaveLength(0);
    expect(base.calls.some((c) => c.tool === 'note_append')).toBe(false);
    expect(readCaseSession(callerKey(BEA), scopeKey).session.shown).not.toContain(LUNCH_H);
    expect(readCaseSession(callerKey(BEA), scopeKey).session.skipped).toEqual([MUSIC_H]);
  });

  it('keeps other reviewers and agent-reported verdicts hidden until submission, then reveals conflict, history and verification eligibility note', async () => {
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
        verdict: 'revise',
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
          if (body.verifies) {
            return Promise.reject(
              new ApiError(
                409,
                'review_conflict',
                'check the revision, request ID and latest reviews',
              ),
            );
          }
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

    // Before Bea submits: NO hint of Alex's verdict, agent:helper, or conflict anywhere in the DOM!
    expect(seatsCard).toHaveTextContent(/Independent review: other reviewers' judgments/);
    expect(seatsCard).not.toHaveTextContent(/person:alex|agent:helper|Conflicting|Retain/i);

    await user.click(within(seatsCard).getByRole('button', { name: /Record judgment/ }));
    // Finding #14: accessible name matches visible label when open!
    expect(
      within(seatsCard).getByRole('button', {
        name: 'Close judgment form: seating.md, line 111111111111 (L5)',
      }),
    ).toBeInTheDocument();
    expect(within(seatsCard).getByRole('radio', { name: 'Revise' })).toHaveFocus();
    await user.click(within(seatsCard).getByRole('radio', { name: 'Revise' }));
    await user.click(within(seatsCard).getByRole('radio', { name: /Correction line/ }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Review and confirm' }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Confirm and save judgment' }));

    await within(seatsCard).findByText('Verdict: Revise');
    expect(within(seatsCard).getByText('Conflicting judgments')).toBeInTheDocument();
    expect(seatsCard).toHaveTextContent(/person:alex/);
    expect(seatsCard).toHaveTextContent(/agent:helper/);
    expect(within(seatsCard).getByText('Judgment history (3)')).toBeInTheDocument();

    // Finding #11: attempting to verify an agent who may act for Bea surfaces server eligibility explanation on 409!
    await user.click(within(seatsCard).getByRole('button', { name: /Amend judgment/ }));
    await user.click(within(seatsCard).getByRole('radio', { name: 'Revise' }));
    await user.click(within(seatsCard).getByRole('radio', { name: /Correction line/ }));
    expect(
      within(seatsCard).getByText(/Verification eligibility \(including agent delegation rules\)/),
    ).toBeInTheDocument();
    await user.selectOptions(
      within(seatsCard).getByLabelText('Optional independent verification'),
      '2'.repeat(64),
    );
    await user.click(within(seatsCard).getByRole('button', { name: 'Review and confirm' }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Confirm and save judgment' }));
    const conflictAlert = await within(seatsCard).findByRole('alert');
    expect(conflictAlert).toHaveTextContent(/not eligible for independent verification/);
    expect(submitCalls).toHaveLength(2);
  });

  it('clears checksum and drops stale note lookup when note path changes, retries idempotently, and prevents silent amendment on retry', async () => {
    const history: CaseReview[] = [];
    let failOnce = true;
    let resolvePlanLookup: ((res: ReadResult) => void) | undefined;
    let delayPlanLookup = true;

    const { submitCalls, unmount, user } = setupCaseUi({
      onRead: (note) => {
        if (note === 'sources/plan.md' && delayPlanLookup) {
          delayPlanLookup = false;
          return new Promise<ReadResult>((resolve) => {
            resolvePlanLookup = resolve;
          });
        }
        const r = defaultReads()[note];
        return r ?? new ApiError(404, 'not_found', `no note ${note}`);
      },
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
    const pathInput = within(lunchCard).getByLabelText(/Note path in org/);
    const checksumInput = within(lunchCard).getByLabelText(/Note checksum/);

    // Finding #9: pending lookup blocks confirmation and is discarded when path changes!
    await user.type(pathInput, 'sources/plan.md');
    await user.click(within(lunchCard).getByRole('button', { name: 'Look up revision' }));
    expect(within(lunchCard).getByRole('button', { name: 'Review and confirm' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );

    await user.clear(pathInput);
    await user.type(pathInput, 'sources/budget.md');
    const planRead = defaultReads()['sources/plan.md'];
    await act(async () => {
      if (planRead) resolvePlanLookup?.(planRead);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(checksumInput).toHaveValue('');

    // Look up budget, then edit path back to plan -> checksum clears immediately!
    await user.click(within(lunchCard).getByRole('button', { name: 'Look up revision' }));
    expect(checksumInput).toHaveValue(CHECKSUM_BUDGET);
    await user.clear(pathInput);
    expect(checksumInput).toHaveValue('');
    await user.type(pathInput, 'sources/plan.md');
    await user.click(within(lunchCard).getByRole('button', { name: 'Look up revision' }));
    expect(checksumInput).toHaveValue(CHECKSUM_PLAN);

    await user.click(within(lunchCard).getByRole('button', { name: 'Review and confirm' }));
    await user.click(within(lunchCard).getByRole('button', { name: 'Confirm and save judgment' }));

    const alert = await within(lunchCard).findByRole('alert');
    expect(alert).toHaveTextContent(/lock busy/);
    await user.click(within(lunchCard).getByRole('button', { name: 'Retry submission' }));
    await within(lunchCard).findByText('Verdict: Retain');
    expect(submitCalls).toHaveLength(2);
    expect(submitCalls[1]?.request_id).toBe(submitCalls[0]?.request_id);

    // Finding #2: if another tab's judgment arrives after a 503, Retry MUST NOT silently amend it!
    unmount();
    let firstSeatsSubmit = true;
    const history2: CaseReview[] = [];
    const secondRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readReviews: () => Promise.resolve({ event: EVENT, reviews: [...history2] }),
        submitReview: () => {
          if (firstSeatsSubmit) {
            firstSeatsSubmit = false;
            return Promise.reject(new ApiError(503, 'case_unavailable', 'busy'));
          }
          return Promise.reject(new ApiError(409, 'review_conflict', 'existing review'));
        },
      },
    });
    const seatsCard2 = (await within(secondRun.container).findByText(/Set out 80 chairs/)).closest(
      '[data-case-candidate]',
    ) as HTMLElement;
    await secondRun.user.click(within(seatsCard2).getByRole('button', { name: /Record judgment/ }));
    await secondRun.user.click(within(seatsCard2).getByRole('radio', { name: 'Revise' }));
    await secondRun.user.click(within(seatsCard2).getByRole('radio', { name: /Correction line/ }));
    await secondRun.user.click(
      within(seatsCard2).getByRole('button', { name: 'Review and confirm' }),
    );
    await secondRun.user.click(
      within(seatsCard2).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    await within(seatsCard2).findByRole('button', { name: 'Retry submission' });
    // Exact frozen payload has no amends field.
    expect(secondRun.submitCalls[0]?.amends).toBeUndefined();

    // Another tab saved a judgment for Seating; retrying hits 409 with the exact same frozen
    // request_id and no amends, discards the confirmed payload, reloads history, and drops Retry.
    history2.push({
      id: '7'.repeat(64),
      event: EVENT,
      candidate: SEATS_H,
      verdict: 'retain',
      evidence: planNoteRev,
      reviewer: 'person:bea',
      identity_trust: 'credential',
      provenance: 'human',
      recorded_at: '2026-06-04T09:09:00Z',
    });
    await secondRun.user.click(
      within(seatsCard2).getByRole('button', { name: 'Retry submission' }),
    );
    expect(await within(seatsCard2).findByRole('alert')).toHaveTextContent(/Conflict \(409\)/);
    expect(secondRun.submitCalls).toHaveLength(2);
    expect(secondRun.submitCalls[1]).toEqual(secondRun.submitCalls[0]);
    expect(secondRun.submitCalls[1]?.amends).toBeUndefined();
    expect(within(seatsCard2).queryByRole('button', { name: 'Retry submission' })).toBeNull();
    expect(within(seatsCard2).getByText('Verdict: Retain')).toBeInTheDocument();

    // Refreshing the case closes the editor cleanly and shows the updated state.
    await secondRun.user.click(
      within(secondRun.container).getByRole('button', { name: 'Refresh case' }),
    );
    const refreshedSeatsCard = (
      await within(secondRun.container).findByText(/Set out 80 chairs/)
    ).closest('[data-case-candidate]') as HTMLElement;
    expect(within(refreshedSeatsCard).getByText('Verdict: Retain')).toBeInTheDocument();
    expect(
      within(refreshedSeatsCard).queryByRole('button', { name: 'Retry submission' }),
    ).toBeNull();
    secondRun.unmount();
  });

  it.each([200, 503])(
    'keeps a pending judgment through navigation until POST %i settles',
    async (status) => {
      const history: CaseReview[] = [];
      let release!: () => void;
      const gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      const { user, router, submitCalls } = setupCaseUi({
        cases: {
          readReviews: () => Promise.resolve({ event: EVENT, reviews: [...history] }),
          submitReview: async () => {
            await gate;
            if (status === 503 && submitCalls.length === 1)
              throw new ApiError(503, 'case_unavailable', 'busy');
            const saved: CaseReview = {
              id: 'a'.repeat(64),
              event: EVENT,
              candidate: SEATS_H,
              verdict: 'revise',
              evidence: corrRev,
              reviewer: 'person:bea',
              identity_trust: 'credential',
              provenance: 'human',
              recorded_at: '2026-06-04T09:05:00Z',
            };
            history.push(saved);
            return saved;
          },
        },
      });
      await submitSeating(user);
      await user.click(screen.getByRole('button', { name: 'Close' }));
      expect(screen.getByText('Saving judgment…')).toBeVisible();
      await user.click(screen.getByRole('link', { name: 'Original (before correction)' }));
      await act(() => router.navigate(-1));
      await act(() => router.navigate('/review?event=' + 'b'.repeat(64)));
      expect(screen.getByText('Saving judgment…')).toBeVisible();
      expect(screen.getByRole('button', { name: 'Refresh case' })).toBeDisabled();
      const unload = () => window.dispatchEvent(new Event('beforeunload', { cancelable: true }));
      expect(unload()).toBe(false);
      await act(async () => {
        release();
        await gate;
      });
      if (status === 503) {
        expect(await screen.findByText('Verdict: Unconfirmed')).toBeVisible();
        const leave = vi.spyOn(window, 'confirm').mockReturnValue(false);
        await user.click(screen.getByRole('button', { name: 'Close' }));
        expect(leave).toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: 'Retry submission' }));
        expect(submitCalls[1]).toEqual(submitCalls[0]);
      }
      expect(await screen.findByText('Verdict: Revise')).toBeVisible();
      expect(history).toHaveLength(1);
      expect(unload()).toBe(true);
      await user.click(screen.getByRole('button', { name: 'Close' }));
      expect(screen.queryByText('Verdict: Revise')).toBeNull();
    },
  );

  it('bounds a stalled POST, keeps the exact retry and lets the reviewer leave', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const signals: (AbortSignal | undefined)[] = [];
      const { user, submitCalls } = setupCaseUi({
        cases: {
          submitReview: (_, options) => {
            signals.push(options?.signal);
            // Even a transport that ignores cancellation must not hold the panel.
            return new Promise(() => {});
          },
        },
      });
      await submitSeating(user);
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      expect(screen.getByText(/We do not know whether this was saved/)).toBeVisible();
      expect(signals[0]?.aborted).toBe(true);
      expect(screen.getByRole('button', { name: 'Refresh case' })).toBeEnabled();
      await user.click(screen.getByRole('button', { name: 'Retry submission' }));
      expect(submitCalls).toHaveLength(2);
      expect(submitCalls[1]).toEqual(submitCalls[0]);
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      vi.spyOn(window, 'confirm').mockReturnValue(true);
      await user.click(screen.getByRole('button', { name: 'Close' }));
      expect(screen.queryByText(/Set out 80 chairs/)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('releases navigation on a saved retry and bounds a stalled history read', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let attempts = 0;
      const { user } = setupCaseUi({
        cases: {
          readReviews: () =>
            attempts ? new Promise(() => {}) : Promise.resolve({ event: EVENT, reviews: [] }),
          submitReview: () => {
            if (++attempts === 1)
              return Promise.reject(new ApiError(503, 'case_unavailable', 'busy'));
            return Promise.resolve({
              id: 'a'.repeat(64),
              event: EVENT,
              candidate: SEATS_H,
              verdict: 'revise',
              evidence: corrRev,
              reviewer: 'person:bea',
              identity_trust: 'credential',
              provenance: 'human',
              recorded_at: '2026-06-04T09:05:00Z',
            });
          },
        },
      });
      await submitSeating(user);
      await user.click(screen.getByRole('button', { name: 'Retry submission' }));
      expect(screen.getByText(/The service saved your Revise judgment/)).toBeVisible();
      expect(screen.getByRole('button', { name: 'Refresh case' })).toBeEnabled();
      expect(window.dispatchEvent(new Event('beforeunload', { cancelable: true }))).toBe(true);
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      expect(screen.getByText(/The service saved your Revise judgment/)).toBeVisible();
      expect(screen.getByRole('button', { name: 'Retry loading verdicts' })).toBeVisible();
      expect(screen.queryByRole('button', { name: 'Retry submission' })).toBeNull();
      await user.click(screen.getByRole('button', { name: 'Close' }));
      expect(screen.queryByText(/Set out 80 chairs/)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([
    [404, 'not_found'],
    [410, 'case_expired'],
  ] as const)('keeps only a safe save acknowledgement on history %i', async (status, code) => {
    let reads = 0;
    const { user } = setupCaseUi({
      url: '/review?event=' + EVENT,
      cases: {
        readReviews: () =>
          ++reads === 1
            ? Promise.resolve({ event: EVENT, reviews: [] })
            : Promise.reject(new ApiError(status, code, 'restricted detail')),
      },
    });
    await submitSeating(user);
    expect(screen.getByText(/Judgment saved. The latest verdict is unavailable/)).toBeVisible();
    expect(screen.queryByText(/Set out 80 chairs|restricted detail|Revise/)).toBeNull();
  });

  it('explains a refused save without case details after access is revoked', async () => {
    let revoked = false;
    const denied = new ApiError(404, 'not_found', 'restricted detail');
    const { user } = setupCaseUi({
      url: '/review?event=' + EVENT,
      cases: {
        readCase: () => (revoked ? Promise.reject(denied) : Promise.resolve(makeDetailPage())),
        submitReview: () => {
          revoked = true;
          return Promise.reject(denied);
        },
      },
    });
    await submitSeating(user);
    expect(await screen.findByText(/unavailable with your current access/)).toBeVisible();
    expect(screen.getByText(/Judgment not saved/)).toBeVisible();
    expect(screen.queryByText(/Set out 80 chairs|restricted detail/)).toBeNull();
  });

  it('does not claim an earlier attempt failed when a retry loses access', async () => {
    let attempts = 0;
    const denied = new ApiError(404, 'not_found', 'restricted detail');
    const { user } = setupCaseUi({
      url: '/review?event=' + EVENT,
      cases: {
        readCase: () => (attempts ? Promise.reject(denied) : Promise.resolve(makeDetailPage())),
        submitReview: () =>
          Promise.reject(++attempts === 1 ? new ApiError(0, 'network', 'offline') : denied),
      },
    });
    await submitSeating(user);
    await user.click(screen.getByRole('button', { name: 'Retry submission' }));
    expect(await screen.findByText(/unavailable with your current access/)).toBeVisible();
    expect(screen.getByText(/We do not know whether this was saved/)).toBeVisible();
    expect(screen.queryByText(/Judgment not saved|Set out 80 chairs|restricted detail/)).toBeNull();
  });

  it('retains the frozen retry through cursor expiry, failed page one, Try again and history reads', async () => {
    let reads = 0;
    const { user, submitCalls } = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: (_, query) => {
          if (query?.cursor) return Promise.reject(new ApiError(410, 'cursor_expired', 'expired'));
          if (++reads === 2)
            return Promise.reject(new ApiError(503, 'case_unavailable', 'page one busy'));
          return Promise.resolve(
            makeDetailPage({
              items: [itemSeats],
              more: true,
              cursor: 'next',
              status: 'partial',
            }),
          );
        },
        submitReview: () => Promise.reject(new ApiError(503, 'case_unavailable', 'busy')),
      },
    });
    await submitSeating(user);
    await user.click(screen.getByRole('button', { name: /^Close judgment form:/ }));
    await user.click(screen.getByRole('button', { name: 'Load more candidates' }));
    expect(await screen.findByText('page one busy')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Verdict: Unconfirmed')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Refresh case' }));
    await user.click(await screen.findByRole('button', { name: 'Check saved verdicts' }));
    expect(screen.getByText('Verdict: Unconfirmed')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Retry submission' }));
    expect(submitCalls).toHaveLength(2);
    expect(submitCalls[1]).toEqual(submitCalls[0]);
  });

  it.each([200, 400])(
    'reports a card retry response of %i even without fresh history',
    async (status) => {
      let submitted = false;
      const { user } = setupCaseUi({
        cases: {
          readReviews: () =>
            submitted
              ? Promise.reject(new ApiError(503, 'case_unavailable', 'history busy'))
              : Promise.resolve({ event: EVENT, reviews: [] }),
          submitReview: () => {
            if (!submitted) {
              submitted = true;
              return Promise.reject(new ApiError(503, 'case_unavailable', 'busy'));
            }
            if (status === 400)
              return Promise.reject(new ApiError(400, 'invalid_argument', 'invalid evidence'));
            return Promise.resolve({
              id: 'a'.repeat(64),
              event: EVENT,
              candidate: SEATS_H,
              verdict: 'revise',
              evidence: corrRev,
              reviewer: 'person:bea',
              identity_trust: 'credential',
              provenance: 'human',
              recorded_at: '2026-06-04T09:05:00Z',
            });
          },
        },
      });
      await submitSeating(user);
      await user.click(screen.getByRole('button', { name: /^Close judgment form:/ }));
      await user.click(screen.getByRole('button', { name: 'Retry submission' }));
      if (status === 200) {
        expect(screen.getByText(/The service saved your Revise judgment/)).toBeVisible();
        expect(screen.getByRole('button', { name: 'Retry loading verdicts' })).toBeVisible();
      } else {
        expect(screen.getByText(/Judgment not saved: invalid evidence/)).toBeVisible();
      }
    },
  );

  it('prevents older history responses from overwriting newer saved verdicts and blocks switching editors during pending submission', async () => {
    const historyResolvers: Array<(h: CaseReviewHistory) => void> = [];
    let resolveSeatsSubmit: ((r: CaseReview) => void) | undefined;

    const seatsSaved: CaseReview = {
      id: '1'.repeat(64),
      event: EVENT,
      candidate: SEATS_H,
      verdict: 'revise',
      evidence: corrRev,
      reviewer: 'person:bea',
      identity_trust: 'credential',
      provenance: 'human',
      recorded_at: '2026-06-04T09:01:00Z',
    };
    const lunchSaved: CaseReview = {
      id: '2'.repeat(64),
      event: EVENT,
      candidate: LUNCH_H,
      verdict: 'retain',
      evidence: corrRev,
      reviewer: 'person:bea',
      identity_trust: 'credential',
      provenance: 'human',
      recorded_at: '2026-06-04T09:02:00Z',
    };

    let reviewCalls = 0;
    const { user } = setupCaseUi({
      cases: {
        readReviews: () => {
          reviewCalls += 1;
          if (reviewCalls === 1) return Promise.resolve({ event: EVENT, reviews: [] });
          return new Promise<CaseReviewHistory>((resolve) => {
            historyResolvers.push(resolve);
          });
        },
        submitReview: (body) => {
          if (body.candidate === SEATS_H) {
            return new Promise<CaseReview>((resolve) => {
              resolveSeatsSubmit = resolve;
            });
          }
          return Promise.resolve(lunchSaved);
        },
      },
    });

    await screen.findByText(/Set out 80 chairs/);
    const seatsCard = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    const lunchCard = document.querySelector(`[data-case-candidate="${LUNCH_H}"]`) as HTMLElement;

    await user.click(within(seatsCard).getByRole('button', { name: /Record judgment/ }));
    await user.click(within(seatsCard).getByRole('radio', { name: 'Revise' }));
    await user.click(within(seatsCard).getByRole('radio', { name: /Correction line/ }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Review and confirm' }));
    await user.click(within(seatsCard).getByRole('button', { name: 'Confirm and save judgment' }));

    // Finding #13: while Seating submission is pending, Escape is ignored and Lunch's Record button is disabled!
    await user.keyboard('{Escape}');
    expect(within(seatsCard).getByText('Saving judgment…')).toBeInTheDocument();
    expect(within(lunchCard).getByRole('button', { name: /Record judgment/ })).toBeDisabled();

    // Release Seating save; its post-save history read is delayed (historyResolvers[0]).
    await act(async () => {
      resolveSeatsSubmit?.(seatsSaved);
      await Promise.resolve();
    });
    await within(seatsCard).findByText('Verdict: Revise');

    // Now save Lunch immediately; its history read is historyResolvers[1].
    await user.click(within(lunchCard).getByRole('button', { name: /Record judgment/ }));
    await user.click(within(lunchCard).getByRole('radio', { name: 'Retain' }));
    await user.click(within(lunchCard).getByRole('radio', { name: /Correction line/ }));
    await user.click(within(lunchCard).getByRole('button', { name: 'Review and confirm' }));
    await user.click(within(lunchCard).getByRole('button', { name: 'Confirm and save judgment' }));
    await within(lunchCard).findByText('Verdict: Retain');

    // Finding #8 + S7: release Lunch's history first, then release Seating's OLDER history,
    // awaiting promise continuations so a missing sequence check would definitely fail!
    await act(async () => {
      historyResolvers[1]?.({ event: EVENT, reviews: [seatsSaved, lunchSaved] });
      await Promise.resolve();
      await Promise.resolve();
    });
    await act(async () => {
      historyResolvers[0]?.({ event: EVENT, reviews: [seatsSaved] });
      await Promise.resolve();
      await Promise.resolve();
    });

    // Lunch MUST remain Verdict: Retain (never clobbered back to Unreviewed!).
    expect(within(lunchCard).getByText('Verdict: Retain')).toBeInTheDocument();
    expect(within(seatsCard).getByText('Verdict: Revise')).toBeInTheDocument();
  });

  it('drops stale event param when creating a new correction from the inbox underneath an open case', async () => {
    const otherOld = noteLoc(1, '999999999999', 'org', 'other.md');
    const otherCorr = noteLoc(2, 'feedfacecafe', 'org', 'other.md');
    let saved = false;
    const { user } = setupCaseUi({
      url: `/review?event=${EVENT}`,
      onRoute: (route, args) => {
        if (route === 'review') {
          return {
            items: saved
              ? []
              : [
                  {
                    ...otherOld,
                    kind: 'defect',
                    reason: 'no provenance tag',
                    provenance: null,
                    text: '- [fact] Old policy.',
                  },
                ],
            total: saved ? 0 : 1,
            more: false,
          };
        }
        if (route === 'review_draft') {
          return {
            title: 'Other',
            text: 'New policy. Replaces [[Other#^999999999999]]',
            expected_checksum: CHECKSUM,
            offered_sources: [],
            anchors: [],
          };
        }
        if (route === 'review_correct') {
          saved = true;
          return appendResult({
            vault: 'org',
            note: 'other.md',
            observations: [{ category: 'supersedes', text: 'New policy.', provenance: 'stated' }],
          });
        }
        if (route === 'read' && (args as { note?: string }).note === 'other.md') {
          return {
            loc: { vault: 'org', note: 'other.md', checksum: CHECKSUM },
            text: '- [fact] Old policy.\n- [supersedes] New policy.',
            lines: [
              obsLine({ loc: otherOld, superseded_by: [otherCorr] }),
              obsLine({ loc: otherCorr, category: 'supersedes' }),
            ],
            truncated: false,
          };
        }
        return undefined;
      },
      cases: {
        listCases: () => Promise.resolve(makeListPage()),
        readCase: () => Promise.resolve(makeDetailPage()),
      },
    });

    // Case A (capacity.md) is currently open via ?event=<EVENT>.
    await screen.findByText(/Set out 80 chairs/);

    // Finding #1: correct unrelated item B (other.md) from the inbox underneath!
    await user.click(await screen.findByRole('button', { name: 'Correct' }));
    await user.type(await screen.findByLabelText('Where the owner stated it'), 'Team review');
    await user.click(screen.getByRole('button', { name: 'Append' }));

    // Correction Impact MUST now open other.md (NOT stay pinned to capacity.md's old event!).
    await screen.findByText('New policy.');
    expect(screen.queryByText(/Set out 80 chairs/)).toBeNull();
  });

  it('withholds restricted case data when submission 404 revalidation fails, shows Unknown on 503 history, discards stale pagination on refresh, and handles 410 case_expired everywhere', async () => {
    // Finding #3: submit 404 followed by network failure on revalidation MUST keep restricted case hidden!
    let revalidating = false;
    const accessRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: () =>
          revalidating
            ? Promise.reject(new ApiError(0, 'network', 'offline'))
            : Promise.resolve(makeDetailPage()),
        readReviews: () =>
          revalidating
            ? Promise.reject(new ApiError(0, 'network', 'offline'))
            : Promise.resolve({ event: EVENT, reviews: [] }),
        submitReview: () => {
          revalidating = true;
          return Promise.reject(new ApiError(404, 'not_found', 'no revision case found'));
        },
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    const seatsCard = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    await accessRun.user.click(within(seatsCard).getByRole('button', { name: /Record judgment/ }));
    await accessRun.user.click(within(seatsCard).getByRole('radio', { name: 'Revise' }));
    await accessRun.user.click(within(seatsCard).getByRole('radio', { name: /Correction line/ }));
    await accessRun.user.click(
      within(seatsCard).getByRole('button', { name: 'Review and confirm' }),
    );
    await accessRun.user.click(
      within(seatsCard).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /read access could not be re-verified/,
    );
    expect(screen.queryByText(/Set out 80 chairs/)).toBeNull();
    accessRun.unmount();

    // Finding #5: 503 on readReviews shows Unknown (unavailable), NOT Unreviewed / 0 judged!
    const unavailable = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: () => Promise.resolve(makeDetailPage()),
        readReviews: () => Promise.reject(new ApiError(503, 'case_unavailable', 'history damaged')),
      },
    });
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /Do not assume this case is unreviewed/,
    );
    expect(screen.getByText(/Unavailable — cannot verify/)).toBeInTheDocument();
    expect(screen.getAllByText('Verdict: Unknown (unavailable)')).toHaveLength(4);
    expect(screen.queryByText('Unreviewed')).toBeNull();
    expect(screen.queryByText(/0 judged/)).toBeNull();
    const firstBtn = screen.getByRole('button', {
      name: 'Record judgment: seating.md, line 111111111111 (L5)',
    });
    expect(firstBtn).toBeDisabled();
    unavailable.unmount();

    // Finding #6: Refresh discards an obsolete in-flight pagination response!
    let resolveDelayedPage: ((p: CaseDetailPage) => void) | undefined;
    const stalePaging = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: (_ev, query) => {
          if (!query?.cursor) {
            return Promise.resolve(
              makeDetailPage({
                items: [itemSeats],
                more: true,
                cursor: 'cur-p2',
                status: 'partial',
              }),
            );
          }
          return new Promise<CaseDetailPage>((resolve) => {
            resolveDelayedPage = resolve;
          });
        },
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    await stalePaging.user.click(screen.getByRole('button', { name: 'Load more candidates' }));
    await stalePaging.user.click(screen.getByRole('button', { name: 'Refresh case' }));
    await screen.findByText(/Set out 80 chairs/);
    await act(async () => {
      resolveDelayedPage?.(makeDetailPage({ items: [itemMusic], more: false }));
      await Promise.resolve();
      await Promise.resolve();
    });
    // Old terminal page MUST be ignored: music is absent and Load more candidates remains!
    expect(screen.queryByText(/Book a string quartet/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Load more candidates' })).toBeInTheDocument();
    stalePaging.unmount();

    // Finding #15: explicit 410 case_expired on detail, history, AND submission!
    for (const where of ['detail', 'history', 'submit'] as const) {
      const exp = setupCaseUi({
        url: `/review?event=${EVENT}`,
        cases: {
          readCase: () =>
            where === 'detail'
              ? Promise.reject(new ApiError(410, 'case_expired', 'case expired'))
              : Promise.resolve(makeDetailPage()),
          readReviews: () =>
            where === 'history'
              ? Promise.reject(new ApiError(410, 'case_expired', 'case expired'))
              : Promise.resolve({ event: EVENT, reviews: [] }),
          submitReview: () => Promise.reject(new ApiError(410, 'case_expired', 'case expired')),
        },
      });
      if (where === 'submit') {
        await screen.findByText(/Set out 80 chairs/);
        const c = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
        await exp.user.click(within(c).getByRole('button', { name: /Record judgment/ }));
        await exp.user.click(within(c).getByRole('radio', { name: 'Revise' }));
        await exp.user.click(within(c).getByRole('radio', { name: /Correction line/ }));
        await exp.user.click(within(c).getByRole('button', { name: 'Review and confirm' }));
        await exp.user.click(within(c).getByRole('button', { name: 'Confirm and save judgment' }));
      }
      expect(await screen.findByRole('alert')).toHaveTextContent(/has expired/);
      expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
      exp.unmount();
    }
  });

  it('paginates Decision review cases past page 1 and surfaces automatic lookup truncation', async () => {
    const event2 = 'f'.repeat(64);
    const listItem2: CaseListItem = { ...listItem, event: event2, commit: 7 };

    // Finding #7a: CaseList Load more cases reaches page 2!
    const listRun = setupCaseUi({
      url: '/review',
      cases: {
        listCases: (query) =>
          Promise.resolve(
            query?.cursor
              ? makeListPage({ cases: [listItem2], more: false, status: 'complete' })
              : makeListPage({ cases: [listItem], more: true, cursor: 'p2', status: 'partial' }),
          ),
      },
    });
    await screen.findByText(/Decision review cases \(1\+\)/);
    await listRun.user.click(screen.getByRole('button', { name: 'Load more cases' }));
    await screen.findByText(/Decision review cases \(2\)/);
    expect(screen.getAllByRole('link', { name: 'Open decision review' })).toHaveLength(2);
    listRun.unmount();

    // Finding #7b: Automatic lookup hitting page limit with more=true reports truncation clearly!
    let pageNo = 0;
    const truncRun = setupCaseUi({
      cases: {
        listCases: () => {
          pageNo += 1;
          return Promise.resolve(
            makeListPage({
              cases: [
                {
                  ...listItem,
                  event: pageNo.toString(16).padStart(64, '0'),
                  correction: {
                    ...listItem.correction,
                    revision: { ...corrRev, line_id: '000000000000' },
                  },
                },
              ],
              more: true,
              cursor: `c-${String(pageNo)}`,
              status: 'partial',
            }),
          );
        },
      },
    });
    expect(
      await screen.findByText(/Automatic case lookup stopped at 20 pages/),
    ).toBeInTheDocument();
    truncRun.unmount();
  });

  it('reads the captured occurrence beyond the initial 2,000 lines of an appended note', async () => {
    const revision = { ...seatsRev, line: 2017 };
    const item = { ...itemSeats, candidate: { ...itemSeats.candidate, revision } };
    setupCaseUi({
      cases: { readCase: () => Promise.resolve(makeDetailPage({ items: [item] })) },
      onRoute: (route, args) => {
        const read = args as { note?: string; lines?: [number, number] };
        if (route !== 'read' || read.note !== 'seating.md') return undefined;
        const [first, last] = read.lines ?? [1, 2000];
        if (first > revision.line || last < revision.line)
          return new ApiError(400, 'invalid_argument', 'missing decision');
        const loc = { vault: 'org', note: revision.note, checksum: CHECKSUM_SEATS_NEW };
        return {
          loc: { ...loc, lines: [first, revision.line + 1] },
          text:
            '\n'.repeat(revision.line - first) +
            '- [decision] Set out 80 chairs.\n- [fact] Chairs are blue.',
          lines: [
            obsLine({
              category: 'decision',
              loc: { ...loc, line_id: revision.line_id, lines: [revision.line, revision.line] },
            }),
          ],
          truncated: false,
        };
      },
    });
    await screen.findByText('Set out 80 chairs.');
    expect(screen.getByRole('button', { name: /Record judgment/ })).toBeEnabled();
  });

  it('handles stale candidates and preserves assigned presentation order across interruptions with fresh client recovery', async () => {
    const staleReads = defaultReads({
      'seating.md': {
        loc: { vault: 'org', note: 'seating.md', checksum: CHECKSUM_SEATS_NEW },
        text: '\n\n\n\n- [decision] Set out 40 chairs.',
        truncated: false,
      },
    });
    const staleRun = setupCaseUi({ reads: staleReads, cases: {} });
    await screen.findByText(/Stale candidate/);
    const seatsCard = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    expect(seatsCard).not.toHaveTextContent(/Set out 40 chairs/);
    expect(within(seatsCard).getByRole('button', { name: /Record judgment/ })).toBeDisabled();
    expect(within(seatsCard).queryByText('Unreviewed')).toBeNull();
    expect(screen.getByText(/0 judged · 3 unreviewed · 1 unavailable/)).toBeInTheDocument();
    staleRun.unmount();

    window.localStorage.clear();
    resetCaseSession();
    resetImpactProgress();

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
    const firstVisit = setupCaseUi({
      cases: {
        readCase: () => Promise.resolve(makeDetailPage({ items: [itemTickets, itemSeats] })),
        readReviews: () => Promise.resolve({ event: EVENT, reviews: savedHistory }),
      },
    });
    await screen.findByText(/Sell 80 tickets/);
    firstVisit.unmount();
    resetCaseSession();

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
    await fresh.user.click(await screen.findByRole('link', { name: 'Open decision review' }));
    await screen.findByText(/Serve lentil soup/);
    const lunchCard = document.querySelector(`[data-case-candidate="${LUNCH_H}"]`) as HTMLElement;
    expect(within(lunchCard).getByText('Verdict: Retain')).toBeInTheDocument();
    expect(screen.getByText(/0 of 4 loaded inspected/)).toBeInTheDocument();
  });

  it('accumulates three candidate pages without resetting to page 1 and restarts cleanly on cursor_expired', async () => {
    const readCaseCalls: Array<string | undefined> = [];
    const pagedRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: (_ev, query) => {
          readCaseCalls.push(query?.cursor);
          if (!query?.cursor) {
            return Promise.resolve(
              makeDetailPage({
                items: [itemSeats],
                more: true,
                cursor: 'cur-2',
                status: 'partial',
              }),
            );
          }
          if (query.cursor === 'cur-2') {
            return Promise.resolve(
              makeDetailPage({
                items: [itemTickets],
                more: true,
                cursor: 'cur-3',
                status: 'partial',
              }),
            );
          }
          return Promise.resolve(
            makeDetailPage({
              items: [itemLunch],
              more: false,
              status: 'complete',
            }),
          );
        },
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    await pagedRun.user.click(screen.getByRole('button', { name: 'Load more candidates' }));
    await screen.findByText(/Sell 80 tickets/);
    await pagedRun.user.click(screen.getByRole('button', { name: 'Load more candidates' }));
    await screen.findByText(/Serve lentil soup/);

    // B1: All three pages stay accumulated and readCase was called exactly once per cursor.
    expect(screen.getByText(/Set out 80 chairs/)).toBeInTheDocument();
    expect(screen.getByText(/Sell 80 tickets/)).toBeInTheDocument();
    expect(screen.getByText(/Serve lentil soup/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load more candidates' })).toBeNull();
    expect(readCaseCalls).toEqual([undefined, 'cur-2', 'cur-3']);
    pagedRun.unmount();

    // S7: Explicit 410 cursor_expired on CaseDecisionReview pagination restarts from page 1.
    let expiredOnce = true;
    const expCaseRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: (_ev, query) => {
          if (query?.cursor && expiredOnce) {
            expiredOnce = false;
            return Promise.reject(new ApiError(410, 'cursor_expired', 'cursor expired'));
          }
          return Promise.resolve(
            makeDetailPage({
              items: [itemSeats],
              more: true,
              cursor: 'cur-next',
              status: 'partial',
            }),
          );
        },
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    await expCaseRun.user.click(screen.getByRole('button', { name: 'Load more candidates' }));
    expect(await screen.findByText(/Reloaded from page 1/)).toBeInTheDocument();
    expCaseRun.unmount();

    // S7 + N1: Explicit 410 cursor_expired on CaseList clears obsolete pages while reloading
    // and only announces completion once replacement page 1 settles.
    let listExpiredOnce = true;
    const listCursors: Array<string | undefined> = [];
    let resolveReloadPage1: ((p: CaseListPage) => void) | undefined;
    const expListRun = setupCaseUi({
      url: '/review',
      cases: {
        listCases: (query) => {
          listCursors.push(query?.cursor);
          if (query?.cursor && listExpiredOnce) {
            listExpiredOnce = false;
            return Promise.reject(new ApiError(410, 'cursor_expired', 'cursor expired'));
          }
          if (!listExpiredOnce && !query?.cursor) {
            return new Promise<CaseListPage>((resolve) => {
              resolveReloadPage1 = resolve;
            });
          }
          return Promise.resolve(
            makeListPage({ cases: [listItem], more: true, cursor: 'c2', status: 'partial' }),
          );
        },
      },
    });
    await screen.findByText(/Decision review cases \(1\+\)/);
    await expListRun.user.click(screen.getByRole('button', { name: 'Load more cases' }));
    // While replacement page 1 is pending: reloading notice shown, stale cases and expired Load more gone!
    expect(await screen.findByText(/reloading from page 1/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load more cases' })).toBeNull();
    expect(screen.queryByText(/reloaded from page 1/)).toBeNull();
    await act(async () => {
      resolveReloadPage1?.(makeListPage({ cases: [listItem], more: false, status: 'complete' }));
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(await screen.findByText(/reloaded from page 1/)).toBeInTheDocument();
    expect(listCursors).toEqual([undefined, 'c2', undefined]);
    expListRun.unmount();
  });

  it('recovers from background history failures during submission, clears old verdicts on refresh, and cancels late note lookups when switching modes', async () => {
    // B2: Background history failure during a pending submission must never permanently lock controls.
    let rejectSeatingHistory: ((err: Error) => void) | undefined;
    let resolveLunchSubmit: ((r: CaseReview) => void) | undefined;
    let historyCall = 0;
    const seatsSaved: CaseReview = {
      id: '1'.repeat(64),
      event: EVENT,
      candidate: SEATS_H,
      verdict: 'revise',
      evidence: corrRev,
      reviewer: 'person:bea',
      identity_trust: 'credential',
      provenance: 'human',
      recorded_at: '2026-06-04T09:01:00Z',
    };
    const lunchSaved: CaseReview = {
      id: '2'.repeat(64),
      event: EVENT,
      candidate: LUNCH_H,
      verdict: 'retain',
      evidence: corrRev,
      reviewer: 'person:bea',
      identity_trust: 'credential',
      provenance: 'human',
      recorded_at: '2026-06-04T09:02:00Z',
    };
    const bgRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readReviews: () => {
          historyCall += 1;
          if (historyCall === 1) return Promise.resolve({ event: EVENT, reviews: [] });
          if (historyCall === 2) {
            return new Promise<CaseReviewHistory>((_resolve, reject) => {
              rejectSeatingHistory = reject;
            });
          }
          return Promise.resolve({ event: EVENT, reviews: [seatsSaved, lunchSaved] });
        },
        submitReview: (body) => {
          if (body.candidate === SEATS_H) return Promise.resolve(seatsSaved);
          return new Promise<CaseReview>((resolve) => {
            resolveLunchSubmit = resolve;
          });
        },
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    const seatsCard = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    const lunchCard = document.querySelector(`[data-case-candidate="${LUNCH_H}"]`) as HTMLElement;

    await bgRun.user.click(within(seatsCard).getByRole('button', { name: /Record judgment/ }));
    await bgRun.user.click(within(seatsCard).getByRole('radio', { name: 'Revise' }));
    await bgRun.user.click(within(seatsCard).getByRole('radio', { name: /Correction line/ }));
    await bgRun.user.click(within(seatsCard).getByRole('button', { name: 'Review and confirm' }));
    await bgRun.user.click(
      within(seatsCard).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    await within(seatsCard).findByText('Verdict: Revise');

    // Start Lunch submission while Seating's post-save history read is still open.
    await bgRun.user.click(within(lunchCard).getByRole('button', { name: /Record judgment/ }));
    await bgRun.user.click(within(lunchCard).getByRole('radio', { name: 'Retain' }));
    await bgRun.user.click(within(lunchCard).getByRole('radio', { name: /Correction line/ }));
    await bgRun.user.click(within(lunchCard).getByRole('button', { name: 'Review and confirm' }));
    await bgRun.user.click(
      within(lunchCard).getByRole('button', { name: 'Confirm and save judgment' }),
    );

    // Fail Seating's earlier history read with 503, then settle Lunch's POST!
    await act(async () => {
      rejectSeatingHistory?.(new ApiError(503, 'case_unavailable', 'history transient'));
      await Promise.resolve();
      resolveLunchSubmit?.(lunchSaved);
      await Promise.resolve();
      await Promise.resolve();
    });
    await within(lunchCard).findByText('Verdict: Retain');
    expect(screen.getByRole('button', { name: 'Refresh case' })).toBeEnabled();
    expect(within(seatsCard).getByRole('button', { name: /Amend judgment/ })).toBeEnabled();
    bgRun.unmount();

    // S1: Refresh immediately invalidates old verdicts until new history settles.
    let resolveRefreshHistory: ((h: CaseReviewHistory) => void) | undefined;
    let revCalls = 0;
    const refreshRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readReviews: () => {
          revCalls += 1;
          if (revCalls === 1) return Promise.resolve({ event: EVENT, reviews: [] });
          return new Promise<CaseReviewHistory>((resolve) => {
            resolveRefreshHistory = resolve;
          });
        },
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    await refreshRun.user.click(screen.getByRole('button', { name: 'Refresh case' }));
    await screen.findByText(/Set out 80 chairs/);
    const refreshedSeats = document.querySelector(
      `[data-case-candidate="${SEATS_H}"]`,
    ) as HTMLElement;
    expect(within(refreshedSeats).getByText('Verdict: Loading…')).toBeInTheDocument();
    expect(within(refreshedSeats).getByRole('button', { name: /Record judgment/ })).toBeDisabled();
    await act(async () => {
      resolveRefreshHistory?.({
        event: EVENT,
        reviews: [{ ...seatsSaved, verdict: 'retain' }],
      });
      await Promise.resolve();
      await Promise.resolve();
    });
    await within(refreshedSeats).findByText('Verdict: Retain');
    refreshRun.unmount();

    // S3: Late note lookup after switching to Correction line must NOT wipe confirmedPayload!
    let resolvePlanLookup: ((r: ReadResult) => void) | undefined;
    let resolveDelayedPost: ((r: CaseReview) => void) | undefined;
    let rejectDelayedPost: ((e: Error) => void) | undefined;
    let postCount = 0;
    const modeHistory: CaseReview[] = [];
    const modeSwitchRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      onRead: (note) => {
        if (note === 'sources/plan.md') {
          return new Promise<ReadResult>((resolve) => {
            resolvePlanLookup = resolve;
          });
        }
        return defaultReads()[note] ?? new ApiError(404, 'not_found', note);
      },
      cases: {
        readReviews: () => Promise.resolve({ event: EVENT, reviews: [...modeHistory] }),
        submitReview: () => {
          postCount += 1;
          if (postCount === 1) {
            return new Promise<CaseReview>((resolve, reject) => {
              resolveDelayedPost = resolve;
              rejectDelayedPost = reject;
            });
          }
          modeHistory.push(seatsSaved);
          return Promise.resolve(seatsSaved);
        },
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    const card = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    await modeSwitchRun.user.click(within(card).getByRole('button', { name: /Record judgment/ }));
    await modeSwitchRun.user.click(within(card).getByRole('radio', { name: 'Revise' }));
    await modeSwitchRun.user.click(
      within(card).getByRole('radio', { name: /Another pre-change note in org/ }),
    );
    await modeSwitchRun.user.type(
      within(card).getByLabelText(/Note path in org/),
      'sources/plan.md',
    );
    await modeSwitchRun.user.click(within(card).getByRole('button', { name: 'Look up revision' }));
    // Switch to Correction line while note lookup is pending, confirm & submit.
    await modeSwitchRun.user.click(within(card).getByRole('radio', { name: /Correction line/ }));
    await modeSwitchRun.user.click(
      within(card).getByRole('button', { name: 'Review and confirm' }),
    );
    await modeSwitchRun.user.click(
      within(card).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    // Resolve the stale note lookup while POST is pending, then reject POST with 503.
    const planRead = defaultReads()['sources/plan.md'];
    await act(async () => {
      if (planRead) resolvePlanLookup?.(planRead);
      await Promise.resolve();
      rejectDelayedPost?.(new ApiError(503, 'case_unavailable', 'busy'));
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(resolveDelayedPost).toBeDefined();
    // Retry button MUST still be present with the exact original request_id!
    await modeSwitchRun.user.click(within(card).getByRole('button', { name: 'Retry submission' }));
    await within(card).findByText('Verdict: Revise');
    expect(modeSwitchRun.submitCalls).toHaveLength(2);
    expect(modeSwitchRun.submitCalls[1]?.request_id).toBe(modeSwitchRun.submitCalls[0]?.request_id);
    modeSwitchRun.unmount();
  });

  it('guards note freshness sequencing, reconnects exposure tracking after revalidation, hides cross-session CaseList data, and shows replacement warnings on explicit-event routes', async () => {
    // S4: Delayed background note read (fresh A) must NOT overwrite a newer 409 conflict read (stale B)!
    let resolveBackgroundSeatsRead: ((r: ReadResult) => void) | undefined;
    let seatsReadCount = 0;
    const seqRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      onRead: (note) => {
        if (note === 'seating.md') {
          seatsReadCount += 1;
          if (seatsReadCount === 1) return defaultReads()['seating.md'] as ReadResult;
          if (seatsReadCount === 2) {
            return new Promise<ReadResult>((resolve) => {
              resolveBackgroundSeatsRead = resolve;
            });
          }
          return Promise.resolve({
            loc: { vault: 'org', note: 'seating.md', checksum: CHECKSUM_SEATS_NEW },
            text: '\n\n\n\n- [decision] Set out 40 chairs.',
            truncated: false,
          });
        }
        return defaultReads()[note] ?? new ApiError(404, 'not_found', note);
      },
      cases: {
        submitReview: () => Promise.reject(new ApiError(409, 'review_conflict', 'stale')),
      },
    });
    await screen.findByText(/Sell 80 tickets/);
    const seatsCard = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    await seqRun.user.click(within(seatsCard).getByRole('button', { name: /Record judgment/ }));
    await seqRun.user.click(within(seatsCard).getByRole('radio', { name: 'Revise' }));
    await seqRun.user.click(within(seatsCard).getByRole('radio', { name: /Correction line/ }));
    await seqRun.user.click(within(seatsCard).getByRole('button', { name: 'Review and confirm' }));
    publishMemoryChange('look');
    await waitFor(() => expect(seatsReadCount).toBe(2), { timeout: 2000 });
    await seqRun.user.click(
      within(seatsCard).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    await within(seatsCard).findByText(/Stale candidate/);
    expect(await within(seatsCard).findByRole('alert')).toHaveTextContent(/Conflict \(409\)/);
    expect(within(seatsCard).getByRole('button', { name: 'Review and confirm' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    // Release the OLD background read with fresh checksum A -> stale warning MUST remain!
    const oldSeatsRead = defaultReads()['seating.md'];
    await act(async () => {
      if (oldSeatsRead) resolveBackgroundSeatsRead?.(oldSeatsRead);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(within(seatsCard).getByText(/Stale candidate/)).toBeInTheDocument();
    seqRun.unmount();

    // S5: Successful 404 access revalidation reconnects IntersectionObserver to newly mounted cards!
    window.localStorage.clear();
    resetCaseSession();
    const io = installFakeIntersectionObserver();
    const revalRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        submitReview: () =>
          Promise.reject(new ApiError(404, 'not_found', 'evidence outside capture')),
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    io.intersect([SEATS_H]);
    expect(screen.getByText(/Shown in this review: 1 of 4 loaded/)).toBeInTheDocument();
    const sCard = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    await revalRun.user.click(within(sCard).getByRole('button', { name: /Record judgment/ }));
    await revalRun.user.click(within(sCard).getByRole('radio', { name: 'Revise' }));
    await revalRun.user.click(within(sCard).getByRole('radio', { name: /Correction line/ }));
    await revalRun.user.click(within(sCard).getByRole('button', { name: 'Review and confirm' }));
    await revalRun.user.click(
      within(sCard).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    await screen.findByText(/Submission refused \(404\)/);
    // Scroll newly mounted Music card into view without clicking or focusing it!
    io.intersect([MUSIC_H]);
    expect(screen.getByText(/Shown in this review: 2 of 4 loaded/)).toBeInTheDocument();
    revalRun.unmount();

    // S2: In-place session switch on CaseList immediately suppresses previous session's cases!
    const BOB: Session = {
      ...BEA,
      caller: { actor: 'person:bob', chain: ['person:bob'], identity_trust: 'credential' },
    };
    let resolveBobList: ((p: CaseListPage) => void) | undefined;
    let listApiCall = 0;
    const baseApi = fakeApi(() => undefined);
    const sharedApi = {
      ...baseApi,
      cases: {
        listCases: () => {
          listApiCall += 1;
          if (listApiCall === 1) return Promise.resolve(makeListPage());
          return new Promise<CaseListPage>((resolve) => {
            resolveBobList = resolve;
          });
        },
        readCase: () => Promise.resolve(makeDetailPage()),
        readReviews: () => Promise.resolve({ event: EVENT, reviews: [] }),
        submitReview: () => Promise.reject(new ApiError(500, 'internal', 'unused')),
      },
    };
    const listView = render(
      signedIn(<CaseList />, { api: sharedApi, session: BEA, path: '/review' }),
    );
    await screen.findByText(/Decision review cases \(1\)/);
    listView.rerender(signedIn(<CaseList />, { api: sharedApi, session: BOB, path: '/review' }));
    // While Bob's request is still pending, Bea's case list MUST disappear immediately!
    expect(screen.queryByText(/Decision review cases/)).toBeNull();
    expect(screen.queryByText(/capacity\.md/)).toBeNull();
    expect(resolveBobList).toBeDefined();
    listView.unmount();

    // S6: Explicit-event routes (both with coordinates and bare ?event=) show replacement & otherLinks warnings!
    const replacedReads = defaultReads({
      'capacity.md': {
        loc: { vault: 'org', note: 'capacity.md', checksum: CHECKSUM_CORR },
        text: '- [fact] The hall seats 80 people.\n- [supersedes] The hall seats 40 people.\n- [supersedes] The hall seats 30 people.',
        lines: [
          obsLine({
            loc: { ...noteLoc(1, 'abcdef123456', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
            superseded_by: [
              { ...noteLoc(2, 'feedfacecafe', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
              { ...noteLoc(4, 'aaaa1111bbbb', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
            ],
          }),
          obsLine({
            loc: { ...noteLoc(2, 'feedfacecafe', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
            category: 'supersedes',
            superseded_by: [
              { ...noteLoc(3, 'cccc2222dddd', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
            ],
          }),
        ],
        truncated: false,
      },
    });
    for (const url of [
      `/review?vault=org&note=capacity.md&line=abcdef123456&correction=feedfacecafe&event=${EVENT}`,
      `/review?event=${EVENT}`,
    ]) {
      const replRun = setupCaseUi({
        url,
        reads: replacedReads,
        cases: {
          readCase: () => Promise.resolve(makeDetailPage()),
        },
      });
      await screen.findByText(/This correction was replaced by a newer correction/);
      expect(screen.getByRole('link', { name: /cccc2222dddd/ })).toBeInTheDocument();
      expect(
        screen.getByText(/Another replacement exists for the original line/),
      ).toBeInTheDocument();
      expect(screen.getByRole('link', { name: /aaaa1111bbbb/ })).toBeInTheDocument();
      replRun.unmount();
    }
  });

  it('reconciles retries against newer amendments, marks ambiguous failures unconfirmed, protects submissions from cursor_expired, clears stale notes on refresh, cancels lookup on manual checksum edit, ignores unrelated event URL coords, and ignores zero-area intersections', async () => {
    // B1 + S5: Exact retry returning an older superseded record MUST NOT resurrect Retain,
    // and closing an editor after 503 preserves Unconfirmed state + frozen retry payload!
    const recordA: CaseReview = {
      id: 'a'.repeat(64),
      event: EVENT,
      candidate: LUNCH_H,
      verdict: 'retain',
      evidence: corrRev,
      reviewer: 'person:bea',
      identity_trust: 'credential',
      provenance: 'human',
      recorded_at: '2026-06-04T09:01:00Z',
    };
    const recordB: CaseReview = {
      id: 'b'.repeat(64),
      event: EVENT,
      candidate: LUNCH_H,
      verdict: 'revise',
      evidence: corrRev,
      reviewer: 'person:bea',
      identity_trust: 'credential',
      provenance: 'human',
      recorded_at: '2026-06-04T09:02:00Z',
      amends: recordA.id,
    };
    let lunchSubmitCall = 0;
    let resolveReconcileHistory: ((h: CaseReviewHistory) => void) | undefined;
    let historyCalls = 0;
    const retryRun = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readReviews: () => {
          historyCalls += 1;
          if (historyCalls === 1) return Promise.resolve({ event: EVENT, reviews: [] });
          return new Promise<CaseReviewHistory>((resolve) => {
            resolveReconcileHistory = resolve;
          });
        },
        submitReview: () => {
          lunchSubmitCall += 1;
          if (lunchSubmitCall === 1) {
            return Promise.reject(new ApiError(503, 'case_unavailable', 'lost ack'));
          }
          // Rust returns the original committed record A even after another tab amended A -> B!
          return Promise.resolve(recordA);
        },
      },
    });
    await screen.findByText(/Serve lentil soup/);
    const lunchCard = document.querySelector(`[data-case-candidate="${LUNCH_H}"]`) as HTMLElement;
    await retryRun.user.click(within(lunchCard).getByRole('button', { name: /Record judgment/ }));
    await retryRun.user.click(within(lunchCard).getByRole('radio', { name: 'Retain' }));
    await retryRun.user.click(within(lunchCard).getByRole('radio', { name: /Correction line/ }));
    await retryRun.user.click(
      within(lunchCard).getByRole('button', { name: 'Review and confirm' }),
    );
    await retryRun.user.click(
      within(lunchCard).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    await within(lunchCard).findByRole('button', { name: 'Retry submission' });

    // S5 + S2: Close editor instead of retrying -> card MUST show Verdict: Unconfirmed (NOT Unreviewed),
    // hide Skip, count separately in service summary, and preserve Retry submission with original request_id!
    await retryRun.user.click(
      within(lunchCard).getByRole('button', { name: /^Close judgment form:/ }),
    );
    expect(within(lunchCard).getByText('Verdict: Unconfirmed')).toBeInTheDocument();
    expect(within(lunchCard).queryByText('Unreviewed')).toBeNull();
    expect(within(lunchCard).queryByRole('button', { name: /^Skip:/ })).toBeNull();
    expect(screen.getByText(/0 judged · 3 unreviewed · 1 unconfirmed/)).toBeInTheDocument();

    // B1: Click Retry submission from the card -> Rust returns A while history GET is delayed.
    // Card MUST show Verdict: Loading… (NOT resurrect Verdict: Retain!), then settle on Verdict: Revise!
    await retryRun.user.click(within(lunchCard).getByRole('button', { name: 'Retry submission' }));
    expect(within(lunchCard).getByText('Verdict: Loading…')).toBeInTheDocument();
    expect(within(lunchCard).queryByText('Verdict: Retain')).toBeNull();
    expect(retryRun.submitCalls).toHaveLength(2);
    expect(retryRun.submitCalls[1]?.request_id).toBe(retryRun.submitCalls[0]?.request_id);

    await act(async () => {
      resolveReconcileHistory?.({ event: EVENT, reviews: [recordA, recordB] });
      await Promise.resolve();
      await Promise.resolve();
    });
    await within(lunchCard).findByText('Verdict: Revise');
    expect(within(lunchCard).getByText(/Judgment history \(2\)/)).toBeInTheDocument();
    // N2: History entries include their own short review ID matching amends/verifies references.
    expect(within(lunchCard).getByText('aaaaaaaa')).toBeInTheDocument();
    expect(within(lunchCard).getByText('bbbbbbbb')).toBeInTheDocument();
    retryRun.unmount();

    // B2: Load more candidates is disabled during pending POST and any in-flight pagination is aborted!
    let resolvePage2: ((p: CaseDetailPage) => void) | undefined;
    let rejectPage2: ((e: Error) => void) | undefined;
    let resolveSeatsPost: ((r: CaseReview) => void) | undefined;
    const b2Saved: CaseReview = { ...recordA, candidate: SEATS_H, verdict: 'revise' };
    const b2History: CaseReview[] = [];
    const b2Run = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: (_ev, query) => {
          if (!query?.cursor) {
            return Promise.resolve(
              makeDetailPage({ items: [itemSeats], more: true, cursor: 'p2', status: 'partial' }),
            );
          }
          return new Promise<CaseDetailPage>((resolve, reject) => {
            resolvePage2 = resolve;
            rejectPage2 = reject;
          });
        },
        readReviews: () => Promise.resolve({ event: EVENT, reviews: [...b2History] }),
        submitReview: () =>
          new Promise<CaseReview>((resolve) => {
            resolveSeatsPost = (r) => {
              b2History.push(r);
              resolve(r);
            };
          }),
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    await b2Run.user.click(screen.getByRole('button', { name: 'Load more candidates' }));
    const sCardB2 = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    await b2Run.user.click(within(sCardB2).getByRole('button', { name: /Record judgment/ }));
    await b2Run.user.click(within(sCardB2).getByRole('radio', { name: 'Revise' }));
    await b2Run.user.click(within(sCardB2).getByRole('radio', { name: /Correction line/ }));
    await b2Run.user.click(within(sCardB2).getByRole('button', { name: 'Review and confirm' }));
    await b2Run.user.click(
      within(sCardB2).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    expect(screen.getByRole('button', { name: 'Load more candidates' })).toBeDisabled();
    expect(resolvePage2).toBeDefined();
    // Even if the aborted page-2 request rejects with cursor_expired, it MUST NOT discard the POST!
    await act(async () => {
      rejectPage2?.(new ApiError(410, 'cursor_expired', 'cursor expired'));
      await Promise.resolve();
      resolveSeatsPost?.(b2Saved);
      await Promise.resolve();
      await Promise.resolve();
    });
    await within(sCardB2).findByText('Verdict: Revise');
    b2Run.unmount();

    // S2: Refresh clears obsolete noteReads immediately so old text is NOT shown as fresh while pending!
    let resolveRefreshedSeating: ((r: ReadResult) => void) | undefined;
    let seatsReads = 0;
    const s2Run = setupCaseUi({
      url: `/review?event=${EVENT}`,
      onRead: (note) => {
        if (note === 'seating.md') {
          seatsReads += 1;
          if (seatsReads === 1) return defaultReads()['seating.md'] as ReadResult;
          return new Promise<ReadResult>((resolve) => {
            resolveRefreshedSeating = resolve;
          });
        }
        return defaultReads()[note] ?? new ApiError(404, 'not_found', note);
      },
      cases: {
        readCase: () => Promise.resolve(makeDetailPage()),
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    await s2Run.user.click(screen.getByRole('button', { name: 'Refresh case' }));
    await screen.findByText(/Sell 80 tickets/);
    const s2Card = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    expect(within(s2Card).queryByText(/Set out 80 chairs/)).toBeNull();
    expect(within(s2Card).getByText(/open in Inspector/i)).toBeInTheDocument();
    expect(within(s2Card).getByRole('button', { name: /Record judgment/ })).toBeDisabled();
    await act(async () => {
      resolveRefreshedSeating?.({
        loc: { vault: 'org', note: 'seating.md', checksum: CHECKSUM_SEATS_NEW },
        text: '\n\n\n\n- [decision] Set out 40 chairs.',
        truncated: false,
      });
      await Promise.resolve();
      await Promise.resolve();
    });
    await within(s2Card).findByText(/Stale candidate/);
    s2Run.unmount();

    // S3: Delayed lookup must NOT overwrite a manually typed checksum!
    let resolveSlowPlan: ((r: ReadResult) => void) | undefined;
    const s3Run = setupCaseUi({
      url: `/review?event=${EVENT}`,
      onRead: (note) => {
        if (note === 'sources/plan.md') {
          return new Promise<ReadResult>((resolve) => {
            resolveSlowPlan = resolve;
          });
        }
        return defaultReads()[note] ?? new ApiError(404, 'not_found', note);
      },
      cases: {
        readCase: () => Promise.resolve(makeDetailPage()),
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    const s3Card = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    await s3Run.user.click(within(s3Card).getByRole('button', { name: /Record judgment/ }));
    await s3Run.user.click(
      within(s3Card).getByRole('radio', { name: /Another pre-change note in org/ }),
    );
    await s3Run.user.type(within(s3Card).getByLabelText(/Note path in org/), 'sources/plan.md');
    await s3Run.user.click(within(s3Card).getByRole('button', { name: 'Look up revision' }));
    const manualChecksum = `sha256:${'a'.repeat(64)}`;
    const csInput = within(s3Card).getByLabelText(/Note checksum/);
    await s3Run.user.type(csInput, manualChecksum);
    const planRead = defaultReads()['sources/plan.md'];
    await act(async () => {
      if (planRead) resolveSlowPlan?.(planRead);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(csInput).toHaveValue(manualChecksum);
    s3Run.unmount();

    // S4: Explicit ?event=<A> with unrelated superseded coordinates for other.md MUST NOT show other.md's warning!
    const otherSupersededReads = defaultReads({
      'other.md': {
        loc: { vault: 'org', note: 'other.md', checksum: CHECKSUM },
        text: '- [fact] Old.\n- [supersedes] Mid.\n- [supersedes] New.',
        lines: [
          obsLine({
            loc: noteLoc(1, '1111aaaa2222', 'org', 'other.md'),
            superseded_by: [noteLoc(2, '3333bbbb4444', 'org', 'other.md')],
          }),
          obsLine({
            loc: noteLoc(2, '3333bbbb4444', 'org', 'other.md'),
            category: 'supersedes',
            superseded_by: [noteLoc(3, '5555cccc6666', 'org', 'other.md')],
          }),
        ],
        truncated: false,
      },
    });
    const s4Run = setupCaseUi({
      url: `/review?vault=org&note=other.md&line=1111aaaa2222&correction=3333bbbb4444&event=${EVENT}`,
      reads: otherSupersededReads,
      cases: {
        readCase: () => Promise.resolve(makeDetailPage()),
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    expect(screen.queryByText(/This correction was replaced by a newer correction/)).toBeNull();
    expect(screen.queryByText(/5555cccc6666/)).toBeNull();
    s4Run.unmount();

    // N2: Zero-area intersection (isIntersecting=true, intersectionRatio=0) MUST NOT record shown!
    window.localStorage.clear();
    resetCaseSession();
    const io = installFakeIntersectionObserver();
    const n2Run = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: () => Promise.resolve(makeDetailPage()),
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    io.intersect([SEATS_H], 0);
    expect(screen.getByText(/Shown in this review: 0 of 4 loaded/)).toBeInTheDocument();
    io.intersect([SEATS_H], 0.25);
    expect(screen.getByText(/Shown in this review: 1 of 4 loaded/)).toBeInTheDocument();
    n2Run.unmount();
  });

  it('invalidates history immediately on 409 conflict, blocks overlapping card retries and open editors, preserves unconfirmed retries across cursor_expired, keeps inspection marks stable across duplicate line_ids, refreshes replacement warnings on auto-matched cases, and avoids contradicting empty inbox copy', async () => {
    // Round 4 B1: 409 conflict immediately invalidates history so no candidate looks Unreviewed
    // and Lunch cannot abort Seating's conflict reconciliation!
    const beaRetain: CaseReview = {
      id: 'c'.repeat(64),
      event: EVENT,
      candidate: SEATS_H,
      verdict: 'retain',
      evidence: corrRev,
      reviewer: 'person:bea',
      identity_trust: 'credential',
      provenance: 'human',
      recorded_at: '2026-06-04T09:05:00Z',
    };
    let conflictHistoryResolve: ((h: CaseReviewHistory) => void) | undefined;
    let b1HistoryCalls = 0;
    const b1Run = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readReviews: () => {
          b1HistoryCalls += 1;
          if (b1HistoryCalls === 1) return Promise.resolve({ event: EVENT, reviews: [] });
          return new Promise<CaseReviewHistory>((resolve) => {
            conflictHistoryResolve = resolve;
          });
        },
        submitReview: () => Promise.reject(new ApiError(409, 'review_conflict', 'existing review')),
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    const seatsB1 = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    const lunchB1 = document.querySelector(`[data-case-candidate="${LUNCH_H}"]`) as HTMLElement;
    await b1Run.user.click(within(seatsB1).getByRole('button', { name: /Record judgment/ }));
    await b1Run.user.click(within(seatsB1).getByRole('radio', { name: 'Revise' }));
    await b1Run.user.click(within(seatsB1).getByRole('radio', { name: /Correction line/ }));
    await b1Run.user.click(within(seatsB1).getByRole('button', { name: 'Review and confirm' }));
    await b1Run.user.click(
      within(seatsB1).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    // While Seating's conflict history GET is delayed: Seating is Loading (NOT Unreviewed), Skip is gone,
    // and Lunch's Record judgment button is disabled!
    await within(seatsB1).findByText('Verdict: Loading…');
    expect(within(seatsB1).queryByText('Unreviewed')).toBeNull();
    expect(within(seatsB1).queryByRole('button', { name: /^Skip:/ })).toBeNull();
    expect(within(lunchB1).getByRole('button', { name: /Record judgment/ })).toBeDisabled();
    await act(async () => {
      conflictHistoryResolve?.({ event: EVENT, reviews: [beaRetain] });
      await Promise.resolve();
      await Promise.resolve();
    });
    await within(seatsB1).findByText('Verdict: Retain');
    expect(within(lunchB1).getByRole('button', { name: /Record judgment/ })).toBeEnabled();
    b1Run.unmount();

    // Round 4 S1: Card-level Retry disables Confirm in another open JudgmentEditor (mutual exclusion)!
    let resolveSeatingRetry: ((r: CaseReview) => void) | undefined;
    let s1Calls = 0;
    const s1History: CaseReview[] = [];
    const s1Run = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readReviews: () => Promise.resolve({ event: EVENT, reviews: [...s1History] }),
        submitReview: () => {
          s1Calls += 1;
          if (s1Calls === 1) return Promise.reject(new ApiError(503, 'case_unavailable', 'busy'));
          return new Promise<CaseReview>((resolve) => {
            resolveSeatingRetry = (r) => {
              s1History.push(r);
              resolve(r);
            };
          });
        },
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    const seatsS1 = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    const lunchS1 = document.querySelector(`[data-case-candidate="${LUNCH_H}"]`) as HTMLElement;
    await s1Run.user.click(within(seatsS1).getByRole('button', { name: /Record judgment/ }));
    await s1Run.user.click(within(seatsS1).getByRole('radio', { name: 'Revise' }));
    await s1Run.user.click(within(seatsS1).getByRole('radio', { name: /Correction line/ }));
    await s1Run.user.click(within(seatsS1).getByRole('button', { name: 'Review and confirm' }));
    await s1Run.user.click(
      within(seatsS1).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    await within(seatsS1).findByRole('button', { name: 'Retry submission' });
    await s1Run.user.click(within(seatsS1).getByRole('button', { name: /^Close judgment form:/ }));

    // Open Lunch and advance to confirmation while Seating is unconfirmed.
    await s1Run.user.click(within(lunchS1).getByRole('button', { name: /Record judgment/ }));
    await s1Run.user.click(within(lunchS1).getByRole('radio', { name: 'Retain' }));
    await s1Run.user.click(within(lunchS1).getByRole('radio', { name: /Correction line/ }));
    await s1Run.user.click(within(lunchS1).getByRole('button', { name: 'Review and confirm' }));

    // Start Seating's card-level Retry -> Lunch's Confirm button MUST be disabled!
    await s1Run.user.click(within(seatsS1).getByRole('button', { name: 'Retry submission' }));
    expect(
      within(lunchS1).getByRole('button', { name: 'Confirm and save judgment' }),
    ).toBeDisabled();
    expect(s1Run.submitCalls).toHaveLength(2);
    await act(async () => {
      resolveSeatingRetry?.({ ...beaRetain, verdict: 'revise' });
      await Promise.resolve();
      await Promise.resolve();
    });
    await within(seatsS1).findByText('Verdict: Revise');
    expect(
      within(lunchS1).getByRole('button', { name: 'Confirm and save judgment' }),
    ).toBeEnabled();
    s1Run.unmount();

    // Round 4 S3: Automatic cursor_expired preserves unconfirmed retry payload and request_id!
    let s3FailOnce = true;
    let s3CursorExpiredOnce = true;
    const s3History: CaseReview[] = [];
    const s3Run = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: (_ev, query) => {
          if (query?.cursor && s3CursorExpiredOnce) {
            s3CursorExpiredOnce = false;
            return Promise.reject(new ApiError(410, 'cursor_expired', 'cursor expired'));
          }
          return Promise.resolve(
            makeDetailPage({ items: [itemSeats], more: true, cursor: 'cur-2', status: 'partial' }),
          );
        },
        readReviews: () => Promise.resolve({ event: EVENT, reviews: [...s3History] }),
        submitReview: () => {
          if (s3FailOnce) {
            s3FailOnce = false;
            return Promise.reject(new ApiError(503, 'case_unavailable', 'busy'));
          }
          const saved: CaseReview = { ...beaRetain, verdict: 'revise' };
          s3History.push(saved);
          return Promise.resolve(saved);
        },
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    const seatsS3 = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    await s3Run.user.click(within(seatsS3).getByRole('button', { name: /Record judgment/ }));
    await s3Run.user.click(within(seatsS3).getByRole('radio', { name: 'Revise' }));
    await s3Run.user.click(within(seatsS3).getByRole('radio', { name: /Correction line/ }));
    await s3Run.user.click(within(seatsS3).getByRole('button', { name: 'Review and confirm' }));
    await s3Run.user.click(
      within(seatsS3).getByRole('button', { name: 'Confirm and save judgment' }),
    );
    await within(seatsS3).findByRole('button', { name: 'Retry submission' });
    await s3Run.user.click(within(seatsS3).getByRole('button', { name: /^Close judgment form:/ }));

    // Trigger automatic cursor_expired reload -> Unconfirmed state and original request_id survive!
    await s3Run.user.click(screen.getByRole('button', { name: 'Load more candidates' }));
    await screen.findByText(/Reloaded from page 1/);
    const reloadedS3 = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    expect(within(reloadedS3).getByText('Verdict: Unconfirmed')).toBeInTheDocument();
    await s3Run.user.click(within(reloadedS3).getByRole('button', { name: 'Retry submission' }));
    await within(reloadedS3).findByText('Verdict: Revise');
    expect(s3Run.submitCalls).toHaveLength(2);
    expect(s3Run.submitCalls[1]?.request_id).toBe(s3Run.submitCalls[0]?.request_id);
    s3Run.unmount();

    // Round 4 S4: Marking page-1 line 5 inspected stays intact when page-2 arrives with duplicate line_id at line 12!
    window.localStorage.clear();
    resetImpactProgress();
    const dupLine12Handle = 'd'.repeat(64);
    const itemSeatsDup12: CaseCandidateProjection = {
      ...itemSeats,
      candidate: {
        ...itemSeats.candidate,
        revision: { ...seatsRev, handle: dupLine12Handle, line: 12 },
      },
    };
    const s4Run = setupCaseUi({
      url: `/review?event=${EVENT}`,
      cases: {
        readCase: (_ev, query) =>
          Promise.resolve(
            query?.cursor
              ? makeDetailPage({ items: [itemSeatsDup12], more: false, status: 'complete' })
              : makeDetailPage({
                  items: [itemSeats],
                  more: true,
                  cursor: 'p2',
                  status: 'partial',
                }),
          ),
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    const occ1 = document.querySelector(`[data-case-candidate="${SEATS_H}"]`) as HTMLElement;
    await s4Run.user.click(within(occ1).getByRole('button', { name: /^Mark inspected:/ }));
    expect(within(occ1).getByText('Inspected')).toBeInTheDocument();
    await s4Run.user.click(screen.getByRole('button', { name: 'Load more candidates' }));
    await screen.findByText(/line 12/);
    const occ2 = document.querySelector(
      `[data-case-candidate="${dupLine12Handle}"]`,
    ) as HTMLElement;
    expect(within(occ1).getByText('Inspected')).toBeInTheDocument();
    expect(within(occ2).getByText('Not inspected')).toBeInTheDocument();
    s4Run.unmount();

    // Round 4 S5: Refresh case on an auto-matched correction URL picks up a newly written supersession!
    let capReadCalls = 0;
    const s5Run = setupCaseUi({
      onRead: (note) => {
        if (note === 'capacity.md') {
          capReadCalls += 1;
          if (capReadCalls <= 2) return defaultReads()['capacity.md'] as ReadResult;
          return {
            loc: { vault: 'org', note: 'capacity.md', checksum: CHECKSUM_CORR },
            text: '- [fact] The hall seats 80 people.\n- [supersedes] The hall seats 40 people.\n- [supersedes] The hall seats 30 people.',
            lines: [
              obsLine({
                loc: {
                  ...noteLoc(1, 'abcdef123456', 'org', 'capacity.md'),
                  checksum: CHECKSUM_CORR,
                },
                superseded_by: [
                  { ...noteLoc(2, 'feedfacecafe', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
                ],
              }),
              obsLine({
                loc: {
                  ...noteLoc(2, 'feedfacecafe', 'org', 'capacity.md'),
                  checksum: CHECKSUM_CORR,
                },
                category: 'supersedes',
                superseded_by: [
                  { ...noteLoc(3, 'eeee3333ffff', 'org', 'capacity.md'), checksum: CHECKSUM_CORR },
                ],
              }),
            ],
            truncated: false,
          };
        }
        return defaultReads()[note] ?? new ApiError(404, 'not_found', note);
      },
      cases: {
        listCases: () => Promise.resolve(makeListPage()),
        readCase: () => Promise.resolve(makeDetailPage()),
      },
    });
    await screen.findByText(/Set out 80 chairs/);
    expect(screen.queryByText(/This correction was replaced by a newer correction/)).toBeNull();
    await s5Run.user.click(screen.getByRole('button', { name: 'Refresh case' }));
    await screen.findByText(/This correction was replaced by a newer correction/);
    expect(screen.getByRole('link', { name: /eeee3333ffff/ })).toBeInTheDocument();
    s5Run.unmount();

    // Round 4 N1: Empty triage inbox shows "The inbox is empty." (NOT "Nothing to review.") when decision cases exist!
    const n1Run = setupCaseUi({
      url: '/review',
      cases: {
        listCases: () => Promise.resolve(makeListPage()),
      },
    });
    await screen.findByText(/Decision review cases \(1\)/);
    expect(await screen.findByRole('heading', { name: 'The inbox is empty.' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Nothing to review.' })).toBeNull();
    n1Run.unmount();
  });
});
