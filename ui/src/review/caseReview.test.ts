import { describe, expect, it } from 'vitest';

import type {
  CaseCandidateProjection,
  CaseDetailPage,
  CaseLineRevision,
  CaseListItem,
  CaseReview,
} from '../api/cases';
import type { ReadResult } from '../api/generated';
import { CHECKSUM, noteLoc, obsLine } from '../provenance/testing';
import {
  candidateDependentKey,
  caseGapMessages,
  checkCandidateFreshness,
  checkRevisionFreshness,
  evidenceOptionsForCandidate,
  findMatchingCase,
  summarizeCandidateReviews,
} from './caseReview';

const EVENT = 'e'.repeat(64);
const PRIOR_H = '1'.repeat(64);
const CORR_H = '2'.repeat(64);
const SEATS_H = '3'.repeat(64);
const CAP_NOTE_H = '4'.repeat(64);
const PLAN_NOTE_H = '5'.repeat(64);

const OTHER_CHECKSUM = `sha256:${'f'.repeat(64)}`;

const priorRev: CaseLineRevision = {
  kind: 'line',
  handle: PRIOR_H,
  vault: 'org',
  note: 'capacity.md',
  checksum: CHECKSUM,
  line: 1,
  line_id: 'abcdef123456',
};

const corrRev: CaseLineRevision = {
  kind: 'line',
  handle: CORR_H,
  vault: 'org',
  note: 'capacity.md',
  checksum: OTHER_CHECKSUM,
  line: 2,
  line_id: 'feedfacecafe',
};

const seatsRev: CaseLineRevision = {
  kind: 'line',
  handle: SEATS_H,
  vault: 'org',
  note: 'seating.md',
  checksum: CHECKSUM,
  line: 5,
  line_id: '111111111111',
};

const projection: CaseCandidateProjection = {
  candidate: {
    revision: seatsRev,
    reason: 'decision',
    observed: '2026-06-01',
    valid: ['2026-06-01', null],
  },
  paths: [
    [
      {
        from: seatsRev,
        kind: 'mentions',
        to: {
          kind: 'note',
          handle: CAP_NOTE_H,
          vault: 'org',
          note: 'capacity.md',
          checksum: CHECKSUM,
        },
      },
    ],
  ],
  paths_truncated: false,
};

const detail: CaseDetailPage = {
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
  items: [projection],
  more: false,
};

function makeReview(overrides: Partial<CaseReview>): CaseReview {
  return {
    id: '9'.repeat(64),
    event: EVENT,
    candidate: SEATS_H,
    verdict: 'revise',
    evidence: corrRev,
    reviewer: 'person:bea',
    identity_trust: 'credential',
    provenance: 'human',
    recorded_at: '2026-06-04T09:01:00Z',
    ...overrides,
  };
}

describe('summarizeCandidateReviews', () => {
  const bea = { actor: 'person:bea', chain: ['person:bea'], identity_trust: 'credential' as const };

  it('hides other reviewers and agent-reported verdicts until this reviewer submits', () => {
    const alexReview = makeReview({
      id: 'a'.repeat(64),
      reviewer: 'person:alex',
      verdict: 'retain',
    });
    const agentReview = makeReview({
      id: 'b'.repeat(64),
      reviewer: 'person:alex > agent:helper',
      verdict: 'revise',
      provenance: 'agent_reported',
    });

    const beforeSubmit = summarizeCandidateReviews([alexReview, agentReview], SEATS_H, bea);
    expect(beforeSubmit.revealed).toBe(false);
    expect(beforeSubmit.myCurrent).toBeNull();
    expect(beforeSubmit.otherCurrent).toEqual([]);
    expect(beforeSubmit.history).toEqual([]);
    expect(beforeSubmit.hasConflict).toBe(false);
    expect(beforeSubmit.verifiableReviews).toEqual([]);

    const beaReview = makeReview({
      id: 'c'.repeat(64),
      reviewer: 'person:bea',
      verdict: 'revise',
    });
    const afterSubmit = summarizeCandidateReviews(
      [alexReview, agentReview, beaReview],
      SEATS_H,
      bea,
    );
    expect(afterSubmit.revealed).toBe(true);
    expect(afterSubmit.myCurrent?.id).toBe(beaReview.id);
    expect(afterSubmit.otherCurrent.map((r) => r.reviewer)).toEqual([
      'person:alex',
      'person:alex > agent:helper',
    ]);
    expect(afterSubmit.hasConflict).toBe(true);
    expect(afterSubmit.history).toHaveLength(3);
  });

  it('tracks amendments without losing history and computes verifiable reviews', () => {
    const alexInitial = makeReview({
      id: 'a'.repeat(64),
      reviewer: 'person:alex',
      verdict: 'retain',
      recorded_at: '2026-06-04T09:01:00Z',
    });
    const alexAmended = makeReview({
      id: 'b'.repeat(64),
      reviewer: 'person:alex',
      verdict: 'revise',
      amends: alexInitial.id,
      recorded_at: '2026-06-04T09:02:00Z',
    });
    const beaInitial = makeReview({
      id: 'c'.repeat(64),
      reviewer: 'person:bea',
      verdict: 'revise',
      recorded_at: '2026-06-04T09:03:00Z',
    });

    const summary = summarizeCandidateReviews([alexInitial, alexAmended, beaInitial], SEATS_H, bea);
    expect(summary.revealed).toBe(true);
    expect(summary.hasConflict).toBe(false);
    expect(summary.supersededIds.has(alexInitial.id)).toBe(true);
    expect(summary.supersededIds.has(alexAmended.id)).toBe(false);
    expect(summary.otherCurrent.map((r) => r.id)).toEqual([alexAmended.id]);
    expect(summary.verifiableReviews.map((r) => r.id)).toEqual([alexAmended.id]);
    expect(summary.history).toHaveLength(3);
  });
});

describe('caseReview helpers', () => {
  it('extracts deduplicated authorized evidence options keeping whole-note and line targets distinct', () => {
    const options = evidenceOptionsForCandidate(detail, projection);
    expect(options.map((o) => o.handle)).toEqual([CORR_H, PRIOR_H, CAP_NOTE_H, SEATS_H]);
    expect(options[2]?.revision.kind).toBe('note');
    expect(options[3]?.revision.kind).toBe('line');
  });

  it('matches a Correction Impact URL to the newest matching case item', () => {
    const item: CaseListItem = {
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
    expect(
      findMatchingCase([item], {
        vault: 'org',
        note: 'capacity.md',
        line: 'abcdef123456',
        correction: 'feedfacecafe',
      })?.event,
    ).toBe(EVENT);
    expect(
      findMatchingCase([item], {
        vault: 'org',
        note: 'capacity.md',
        line: 'abcdef123456',
        correction: '000000000000',
      }),
    ).toBeUndefined();
    expect(candidateDependentKey(seatsRev)).toBe(JSON.stringify(['seating.md', [5, 5]]));
  });

  it('detects stale revisions without substituting newer text for pre-change text', () => {
    const freshRead: ReadResult = {
      loc: { vault: 'org', note: 'seating.md', checksum: CHECKSUM },
      text: '\n\n\n\n- [decision] Set out 80 chairs.',
      lines: [obsLine({ loc: noteLoc(5, '111111111111', 'org', 'seating.md') })],
      truncated: false,
    };
    const fresh = checkRevisionFreshness(seatsRev, freshRead);
    expect(fresh.status).toBe('fresh');
    expect(fresh.lineText).toContain('Set out 80 chairs');

    const staleRead: ReadResult = {
      ...freshRead,
      loc: { vault: 'org', note: 'seating.md', checksum: OTHER_CHECKSUM },
      text: '\n\n\n\n- [decision] Set out 40 chairs.',
    };
    const stale = checkRevisionFreshness(seatsRev, staleRead);
    expect(stale.status).toBe('stale');
    expect(stale.lineText).toBeUndefined();
    expect(stale.currentChecksum).toBe(OTHER_CHECKSUM);
  });

  it('requires the exact standing decision even after appends and with duplicate IDs', () => {
    const decision = (line: number) =>
      obsLine({
        loc: { ...noteLoc(line, '111111111111', 'org', 'seating.md'), checksum: OTHER_CHECKSUM },
        category: 'decision',
      });
    const read: ReadResult = {
      loc: { vault: 'org', note: 'seating.md', checksum: OTHER_CHECKSUM },
      text: '\n\n\n\n- [decision] Set out 80 chairs.\n- [fact] Chairs are blue.',
      lines: [decision(5)],
      truncated: false,
    };
    expect(checkCandidateFreshness(seatsRev, read).lineText).toBe('Set out 80 chairs.');
    const moved = { ...read, lines: [decision(6)] };
    expect(checkCandidateFreshness(seatsRev, moved).status).toBe('stale');
    const changed = { ...decision(5), loc: { ...decision(5).loc, line_id: '222222222222' } };
    expect(
      checkCandidateFreshness(seatsRev, { ...read, lines: [changed, decision(6)] }).lineText,
    ).toBeUndefined();
    const replaced = {
      ...decision(5),
      superseded_by: [noteLoc(2, 'feedfacecafe', 'org', 'capacity.md')],
    };
    expect(checkCandidateFreshness(seatsRev, { ...read, lines: [replaced] }).status).toBe('stale');
    expect(checkCandidateFreshness(seatsRev, { ...read, lines: [], truncated: true }).status).toBe(
      'unknown',
    );
  });

  it('matches duplicate line_id occurrences by exact physical line and disambiguates inspection keys', () => {
    const firstOcc: CaseLineRevision = {
      ...seatsRev,
      handle: 'a'.repeat(64),
      line: 5,
      line_id: 'dup111111111',
    };
    const secondOcc: CaseLineRevision = {
      ...seatsRev,
      handle: 'b'.repeat(64),
      line: 12,
      line_id: 'dup111111111',
    };
    const dupRead: ReadResult = {
      loc: { vault: 'org', note: 'seating.md', checksum: CHECKSUM },
      text: [
        '',
        '',
        '',
        '',
        '- [decision] First occurrence at line 5.',
        '',
        '',
        '',
        '',
        '',
        '',
        '- [decision] Second occurrence at line 12.',
      ].join('\n'),
      lines: [
        obsLine({ loc: noteLoc(5, 'dup111111111', 'org', 'seating.md') }),
        obsLine({ loc: noteLoc(12, 'dup111111111', 'org', 'seating.md') }),
      ],
      truncated: false,
    };

    expect(checkRevisionFreshness(firstOcc, dupRead).lineText).toContain('line 5');
    expect(checkRevisionFreshness(secondOcc, dupRead).lineText).toContain('line 12');

    // Keys are occurrence-specific and stable even before the second occurrence is seen.
    expect(candidateDependentKey(firstOcc)).toBe(JSON.stringify(['seating.md', [5, 5]]));
    expect(candidateDependentKey(secondOcc)).toBe(JSON.stringify(['seating.md', [12, 12]]));
    expect(candidateDependentKey(firstOcc)).not.toBe(candidateDependentKey(secondOcc));
  });

  it('reports every capture, limit, cut, store and pagination gap explicitly', () => {
    const incompletePage: CaseDetailPage = {
      ...detail,
      status: 'incomplete',
      before: { ...detail.before, complete: false },
      more: true,
      cursor: 'cur1',
      cut: true,
      incomplete_reasons: ['incomplete_capture', 'graph_limit', 'path_limit', 'response_cut'],
    };
    const gaps = caseGapMessages([incompletePage], ['store_gap'], 'capture limit exceeded');
    expect(gaps.some((g) => g.includes('store recorded a capture gap'))).toBe(true);
    expect(gaps.some((g) => g.includes('capture limit exceeded'))).toBe(true);
    expect(gaps.some((g) => g.includes('snapshot had gaps'))).toBe(true);
    expect(gaps.some((g) => g.includes('Graph traversal'))).toBe(true);
    expect(gaps.some((g) => g.includes('path limit'))).toBe(true);
    expect(gaps.some((g) => g.includes('byte cap'))).toBe(true);
    expect(gaps.some((g) => g.includes('Unread candidate pages'))).toBe(true);
    expect(PLAN_NOTE_H).toHaveLength(64);
  });
});
