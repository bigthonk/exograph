import { describe, expect, it } from 'vitest';

import { ApiError, type ApiClient } from '../api/client';
import type { NoteLoc, ObsLine, ReadResult } from '../api/generated';
import { ADA, CHECKSUM, VAULT, noteLoc, obsLine } from '../provenance/testing';
import {
  evaluateCurrentState,
  lineLocKey,
  outgoingContradictionKey,
  type IncomingLinkSummary,
  type ResolvedNode,
} from './current-state';
import {
  cachedLinksCall,
  redactRead,
  refusedKeys,
  watchRefusals,
  withdrawnBy,
  type KnownLineMap,
  type LinksCache,
  type WatchedCall,
} from './useCurrentState';

const CLEAN_INCOMING: IncomingLinkSummary = {
  complete: true,
  supersedes: [],
  contradicts: [],
};

function makeLine(
  num: number,
  id: string,
  overrides: Partial<ObsLine> = {},
  vault = VAULT,
  note = 'decisions/policy.md',
): ObsLine {
  return obsLine({
    loc: noteLoc(num, id, vault, note),
    category: 'decision',
    provenance: 'stated',
    author: ADA,
    written: '2026-11-01',
    date: '2026-11-01',
    valid: { from: '2026-11-01' },
    sources: [{ target: 'Review minutes', resolved: true }],
    ...overrides,
  });
}

function loaded(
  line: ObsLine,
  raw: string,
  incoming: IncomingLinkSummary = CLEAN_INCOMING,
): [string, ResolvedNode] {
  return [lineLocKey(line.loc), { status: 'loaded', loc: line.loc, line, raw, incoming }];
}

describe('evaluateCurrentState', () => {
  it('returns current when verified with no active replacement, withdrawal, or conflict', () => {
    const line = makeLine(8, 'aaaaaaaaaaaa');
    const raw = '- [decision] Ship weekly #stated src:[[Review minutes]] (2026-11-01)';
    const result = evaluateCurrentState({
      line,
      raw,
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map(),
    });
    expect(result.state).toBe('current');
    expect(result.ambiguous).toBe(false);
    expect(result.successors).toEqual([]);
    expect(result.conflicts).toEqual([]);
    expect(result.citations.resolvedSourceCount).toBe(1);
  });

  it('follows two replacements (A -> B -> C) to the applicable terminal successor', () => {
    const locB = noteLoc(10, 'bbbbbbbbbbbb', VAULT, 'decisions/policy.md');
    const locC = noteLoc(12, 'cccccccccccc', VAULT, 'decisions/policy-v3.md');
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-11-01', to: '2026-11-15' },
      superseded_by: [locB],
    });
    const lineB = makeLine(10, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-11-15', to: '2026-12-01' },
      superseded_by: [locC],
    });
    const lineC = makeLine(
      12,
      'cccccccccccc',
      {
        category: 'supersedes',
        valid: { from: '2026-12-01' },
      },
      VAULT,
      'decisions/policy-v3.md',
    );
    const nodes = new Map<string, ResolvedNode>([
      loaded(lineB, '- [supersedes] Use 45 days #stated (2026-11-15)'),
      loaded(lineC, '- [supersedes] Use 60 days #stated (2026-12-01)'),
    ]);

    const now = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Use 30 days #stated (2026-11-01)',
      day: '2026-12-15',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes,
    });
    expect(now.state).toBe('replaced');
    expect(now.ambiguous).toBe(false);
    expect(now.endedOn).toBe('2026-11-15');
    expect(now.successors).toHaveLength(1);
    expect(now.successors[0]).toMatchObject({
      loc: locC,
      body: 'Use 60 days',
      hops: 2,
      state: 'current',
    });

    const middle = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Use 30 days #stated (2026-11-01)',
      day: '2026-11-20',
      asOf: '2026-11-20',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes,
    });
    expect(middle.state).toBe('replaced');
    expect(middle.ambiguous).toBe(false);
    expect(middle.successors).toHaveLength(1);
    expect(middle.successors[0]).toMatchObject({
      loc: locB,
      body: 'Use 45 days',
      hops: 1,
      state: 'current',
    });
    expect(middle.successors[0]?.upcoming).toHaveLength(1);
    expect(middle.successors[0]?.upcoming[0]).toMatchObject({
      kind: 'replacement',
      effectiveFrom: '2026-12-01',
    });

    const before = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Use 30 days #stated (2026-11-01)',
      day: '2026-11-10',
      asOf: '2026-11-10',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes,
    });
    expect(before.state).toBe('current');
    expect(before.upcoming).toHaveLength(1);
    expect(before.upcoming[0]).toMatchObject({
      kind: 'replacement',
      effectiveFrom: '2026-11-15',
    });
  });

  it('marks an explicitly ended decision as withdrawn and flags incomplete replacement checks', () => {
    const line = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-10-01', to: '2026-11-01' },
    });
    const raw =
      '- [decision] @effective[2026-10-01,2026-11-01) Offer free shipping #stated (2026-10-01)';
    const afterEnd = evaluateCurrentState({
      line,
      raw,
      day: '2026-11-05',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map(),
    });
    expect(afterEnd.state).toBe('withdrawn');
    expect(afterEnd.ambiguous).toBe(false);
    expect(afterEnd.endedOn).toBe('2026-11-01');
    expect(afterEnd.successors).toEqual([]);

    // If incoming links failed (503), withdrawal is still known, but absence of replacement is not.
    const failedCheck = evaluateCurrentState({
      line,
      raw,
      day: '2026-11-05',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: {
        complete: false,
        error: new ApiError(503, 'internal', 'Server busy'),
        supersedes: [],
        contradicts: [],
      },
      nodes: new Map(),
    });
    expect(failedCheck.state).toBe('withdrawn');
    expect(failedCheck.ambiguous).toBe(true);
    expect(failedCheck.retryable).toBe(true);

    const beforeEnd = evaluateCurrentState({
      line,
      raw,
      day: '2026-10-15',
      asOf: '2026-10-15',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map(),
    });
    expect(beforeEnd.state).toBe('current');
  });

  it('keeps branching successors ambiguous without picking a winner', () => {
    const lineB1 = makeLine(10, 'b11111111111', {
      category: 'supersedes',
      valid: { from: '2026-11-10' },
    });
    const lineB2 = makeLine(11, 'b22222222222', {
      category: 'supersedes',
      valid: { from: '2026-11-12' },
    });
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-11-01', to: '2026-11-10' },
      superseded_by: [lineB1.loc, lineB2.loc],
    });
    const nodes = new Map<string, ResolvedNode>([
      loaded(lineB1, '- [supersedes] Use SQLite #stated (2026-11-10)'),
      loaded(lineB2, '- [supersedes] Use Postgres #stated (2026-11-12)'),
    ]);
    const result = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Use JSON files #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes,
    });
    expect(result.state).toBe('replaced');
    expect(result.ambiguous).toBe(true);
    expect(result.successors.map((s) => s.body)).toEqual(['Use SQLite', 'Use Postgres']);
  });

  it('marks an active contradiction as disputed, respects effective dates and link-based resolution, and does not dispute future lines', () => {
    const locD = noteLoc(15, 'dddddddddddd', VAULT, 'decisions/review.md');
    const locFix = noteLoc(16, 'eeeeeeeeeeee', VAULT, 'decisions/review.md');
    const lineA = makeLine(8, 'aaaaaaaaaaaa', { valid: { from: '2026-11-01' } });
    // D has no superseded_by field; its resolution arrives via incoming links(D).
    const lineD = makeLine(
      15,
      'dddddddddddd',
      {
        category: 'contradiction',
        valid: { from: '2026-11-10' },
      },
      VAULT,
      'decisions/review.md',
    );
    const lineFix = makeLine(
      16,
      'eeeeeeeeeeee',
      {
        category: 'supersedes',
        valid: { from: '2026-11-20' },
      },
      VAULT,
      'decisions/review.md',
    );
    const incoming: IncomingLinkSummary = {
      complete: true,
      supersedes: [],
      contradicts: [locD],
    };
    const nodes = new Map<string, ResolvedNode>([
      loaded(lineD, '- [contradiction] Legal rejected 30 days #stated (2026-11-10)', {
        complete: true,
        supersedes: [locFix],
        contradicts: [],
      }),
      loaded(lineFix, '- [supersedes] Legal cleared 30 days #stated (2026-11-20)'),
    ]);

    const before = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] 30 days #stated (2026-11-01)',
      day: '2026-11-05',
      asOf: '2026-11-05',
      readableVaults: [VAULT],
      incoming,
      nodes,
    });
    expect(before.state).toBe('current');
    expect(before.upcoming).toHaveLength(1);
    expect(before.upcoming[0]?.kind).toBe('contradiction');

    const during = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] 30 days #stated (2026-11-01)',
      day: '2026-11-15',
      asOf: '2026-11-15',
      readableVaults: [VAULT],
      incoming,
      nodes,
    });
    expect(during.state).toBe('disputed');
    expect(during.ambiguous).toBe(true);
    expect(during.conflicts).toHaveLength(1);
    expect(during.conflictDirection).toBe('incoming');

    const after = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] 30 days #stated (2026-11-01)',
      day: '2026-11-25',
      asOf: '2026-11-25',
      readableVaults: [VAULT],
      incoming,
      nodes,
    });
    expect(after.state).toBe('current');
    expect(after.conflicts).toEqual([]);
    expect(after.conflictDirection).toBe('none');

    // Evaluating the active contradiction line itself reports outgoing direction,
    // and mutual contradiction reports both directions.
    const activeContradiction = makeLine(
      15,
      'dddddddddddd',
      {
        category: 'contradiction',
        valid: { from: '2026-11-10' },
        pointers: [
          { type: 'contradicts', target: 'Policy', line_id: 'aaaaaaaaaaaa', resolved: true },
        ],
      },
      VAULT,
      'decisions/review.md',
    );
    const outgoingOnly = evaluateCurrentState({
      line: activeContradiction,
      raw: '- [contradiction] Legal rejected 30 days #stated (2026-11-10)',
      day: '2026-11-15',
      asOf: '2026-11-15',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([loaded(lineA, '- [decision] 30 days #stated (2026-11-01)')]),
      outgoingContradictions: new Map([
        [
          outgoingContradictionKey(activeContradiction.loc, 'Policy', 'aaaaaaaaaaaa'),
          loaded(lineA, '- [decision] 30 days #stated (2026-11-01)')[1],
        ],
      ]),
    });
    expect(outgoingOnly.state).toBe('disputed');
    expect(outgoingOnly.conflictDirection).toBe('outgoing');

    const counterLoc = noteLoc(18, 'abababababab', VAULT, 'decisions/review.md');
    const counterLine = makeLine(
      18,
      'abababababab',
      { category: 'contradiction', valid: { from: '2026-11-12' } },
      VAULT,
      'decisions/review.md',
    );
    const bothDirections = evaluateCurrentState({
      line: activeContradiction,
      raw: '- [contradiction] Legal rejected 30 days #stated (2026-11-10)',
      day: '2026-11-15',
      asOf: '2026-11-15',
      readableVaults: [VAULT],
      incoming: { complete: true, supersedes: [], contradicts: [counterLoc] },
      nodes: new Map([
        loaded(lineA, '- [decision] 30 days #stated (2026-11-01)'),
        loaded(counterLine, '- [contradiction] Counter-claim #stated (2026-11-12)'),
      ]),
      outgoingContradictions: new Map([
        [
          outgoingContradictionKey(activeContradiction.loc, 'Policy', 'aaaaaaaaaaaa'),
          loaded(lineA, '- [decision] 30 days #stated (2026-11-01)')[1],
        ],
      ]),
    });
    expect(bothDirections.state).toBe('disputed');
    expect(bothDirections.conflictDirection).toBe('both');

    // Disputed terminal successors also report incoming, outgoing, and bidirectional conflictDirection.
    const replacedRoot = makeLine(7, '101010101010', {
      valid: { from: '2026-11-01', to: '2026-11-10' },
      superseded_by: [activeContradiction.loc],
    });
    const succOutgoing = evaluateCurrentState({
      line: replacedRoot,
      raw: '- [decision] Original #stated (2026-11-01)',
      day: '2026-11-15',
      asOf: '2026-11-15',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([
        loaded(
          activeContradiction,
          '- [contradiction] Legal rejected 30 days #stated (2026-11-10)',
        ),
        loaded(lineA, '- [decision] 30 days #stated (2026-11-01)'),
      ]),
      outgoingContradictions: new Map([
        [
          outgoingContradictionKey(activeContradiction.loc, 'Policy', 'aaaaaaaaaaaa'),
          loaded(lineA, '- [decision] 30 days #stated (2026-11-01)')[1],
        ],
      ]),
    });
    expect(succOutgoing.state).toBe('replaced');
    expect(succOutgoing.successors[0]?.state).toBe('disputed');
    expect(succOutgoing.successors[0]?.conflictDirection).toBe('outgoing');

    const succBoth = evaluateCurrentState({
      line: replacedRoot,
      raw: '- [decision] Original #stated (2026-11-01)',
      day: '2026-11-15',
      asOf: '2026-11-15',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([
        loaded(
          activeContradiction,
          '- [contradiction] Legal rejected 30 days #stated (2026-11-10)',
          { complete: true, supersedes: [], contradicts: [counterLoc] },
        ),
        loaded(lineA, '- [decision] 30 days #stated (2026-11-01)'),
        loaded(counterLine, '- [contradiction] Counter-claim #stated (2026-11-12)'),
      ]),
      outgoingContradictions: new Map([
        [
          outgoingContradictionKey(activeContradiction.loc, 'Policy', 'aaaaaaaaaaaa'),
          loaded(lineA, '- [decision] 30 days #stated (2026-11-01)')[1],
        ],
      ]),
    });
    expect(succBoth.state).toBe('replaced');
    expect(succBoth.successors[0]?.state).toBe('disputed');
    expect(succBoth.successors[0]?.conflictDirection).toBe('both');

    // A future-dated contradiction itself is not yet in effect before its start date.
    const futureContradiction = makeLine(17, 'ffffffffffff', {
      category: 'contradiction',
      valid: { from: '2026-12-15' },
      pointers: [
        { type: 'contradicts', target: 'Policy', line_id: 'aaaaaaaaaaaa', resolved: true },
      ],
    });
    const futureResult = evaluateCurrentState({
      line: futureContradiction,
      raw: '- [contradiction] Future dispute #stated (2026-12-15)',
      day: '2026-12-01',
      asOf: '2026-12-01',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([loaded(lineA, '- [decision] 30 days #stated (2026-11-01)')]),
      outgoingContradictions: new Map([
        [
          outgoingContradictionKey(futureContradiction.loc, 'Policy', 'aaaaaaaaaaaa'),
          loaded(lineA, '- [decision] 30 days #stated (2026-11-01)')[1],
        ],
      ]),
    });
    expect(futureResult.state).toBe('unverifiable');
    expect(futureResult.notYetEffective).toBe(true);
    expect(futureResult.conflicts).toEqual([]);
  });

  it('withholds hidden successors on revoked access (including mid-verification 403) and uses earliest replacement date', () => {
    const secretLoc = noteLoc(9, '999999999999', 'team/restricted', 'secret-plan.md');
    const readableB = makeLine(10, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-11-20' },
    });
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      // Server-derived start from the hidden branch is Nov 10 (earlier than B's Nov 20).
      valid: { from: '2026-11-01', to: '2026-11-10' },
      superseded_by: [secretLoc, readableB.loc],
    });
    const secretLine = makeLine(
      9,
      '999999999999',
      { category: 'supersedes', valid: { from: '2026-11-10' } },
      'team/restricted',
      'secret-plan.md',
    );
    const result = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Old policy #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([
        loaded(secretLine, '- [supersedes] Secret policy #stated (2026-11-10)'),
        loaded(readableB, '- [supersedes] Public policy #stated (2026-11-20)'),
      ]),
    });
    expect(result.state).toBe('replaced');
    expect(result.endedOn).toBe('2026-11-10');
    expect(result.withheldSuccessors).toBe(1);
    expect(result.ambiguous).toBe(true);
    // Verify BOTH serialized fields AND Set contents contain zero hidden identifiers.
    const allFields = JSON.stringify({
      ...result,
      verifiedReadableKeys: [...result.verifiedReadableKeys],
    });
    expect(allFields).not.toContain('secret-plan');
    expect(allFields).not.toContain('Secret policy');
    expect(allFields).not.toContain('team/restricted');
    expect(allFields).not.toContain('999999999999');
    expect(result.verifiedReadableKeys.has(lineLocKey(readableB.loc))).toBe(true);
    expect(result.verifiedReadableKeys.has(lineLocKey(secretLoc))).toBe(false);

    // A loaded successor whose incoming links later returned accessDenied is also withheld.
    const deniedAfterRead = evaluateCurrentState({
      line: makeLine(8, 'aaaaaaaaaaaa', {
        valid: { from: '2026-11-01', to: '2026-11-20' },
        superseded_by: [readableB.loc],
      }),
      raw: '- [decision] Old policy #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([
        loaded(readableB, '- [supersedes] Revoked mid-flight #stated (2026-11-20)', {
          complete: false,
          accessDenied: true,
          supersedes: [],
          contradicts: [],
        }),
      ]),
    });
    expect(deniedAfterRead.state).toBe('replaced');
    expect(deniedAfterRead.successors).toEqual([]);
    expect(deniedAfterRead.withheldSuccessors).toBe(1);
    const deniedSerialized = JSON.stringify({
      ...deniedAfterRead,
      verifiedReadableKeys: [...deniedAfterRead.verifiedReadableKeys],
    });
    expect(deniedSerialized).not.toContain('Revoked mid-flight');
    expect(deniedAfterRead.verifiedReadableKeys.has(lineLocKey(readableB.loc))).toBe(false);
  });

  it('propagates incomplete intermediate checks and never certifies undated or malformed replacements', () => {
    const lineB = makeLine(10, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-11-10', to: '2026-11-20' },
      superseded_by: [noteLoc(12, 'cccccccccccc', VAULT, 'decisions/policy.md')],
    });
    const lineC = makeLine(12, 'cccccccccccc', {
      category: 'supersedes',
      valid: { from: '2026-11-20' },
    });
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-11-01', to: '2026-11-10' },
      superseded_by: [lineB.loc],
    });
    // When links(B) fails with 503 + Retry-After, B is NOT verified readable (withheld
    // from allowlist & successors), and retry metadata is preserved.
    const failedDirect = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy v1 #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([
        loaded(lineB, '- [supersedes] Secret Policy v2 #stated (2026-11-10)', {
          complete: false,
          error: new ApiError(
            503,
            'internal',
            'Busy on decisions/secret-v2.md',
            undefined,
            undefined,
            15,
          ),
          supersedes: [],
          contradicts: [],
        }),
        loaded(lineC, '- [supersedes] Policy v3 #stated (2026-11-20)'),
      ]),
    });
    expect(failedDirect.state).toBe('unverifiable');
    expect(failedDirect.retryable).toBe(true);
    expect(failedDirect.retryError?.retryAfter).toBe(15);
    expect(failedDirect.verifiedReadableKeys.has(lineLocKey(lineB.loc))).toBe(false);
    const failedDirectDump = JSON.stringify({
      ...failedDirect,
      verifiedReadableKeys: [...failedDirect.verifiedReadableKeys],
    });
    expect(failedDirectDump).not.toContain('Secret Policy v2');
    expect(failedDirectDump).not.toContain('secret-v2.md');

    // When B is verified readable but B's successor C fails links(C) with 503, A is
    // replaced & ambiguous, retryable with C's Retry-After, and C is withheld.
    const failedSecondHop = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy v1 #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([
        loaded(lineB, '- [supersedes] Policy v2 #stated (2026-11-10)'),
        loaded(lineC, '- [supersedes] Secret Policy v3 #stated (2026-11-20)', {
          complete: false,
          error: new ApiError(
            503,
            'internal',
            'Busy on decisions/secret-v3.md',
            undefined,
            undefined,
            25,
          ),
          supersedes: [],
          contradicts: [],
        }),
      ]),
    });
    expect(failedSecondHop.state).toBe('replaced');
    expect(failedSecondHop.ambiguous).toBe(true);
    expect(failedSecondHop.retryable).toBe(true);
    expect(failedSecondHop.retryError?.retryAfter).toBe(25);
    expect(failedSecondHop.verifiedReadableKeys.has(lineLocKey(lineC.loc))).toBe(false);
    const failedSecondDump = JSON.stringify({
      ...failedSecondHop,
      verifiedReadableKeys: [...failedSecondHop.verifiedReadableKeys],
    });
    expect(failedSecondDump).not.toContain('Secret Policy v3');
    expect(failedSecondDump).not.toContain('secret-v3.md');

    // A replacement reference missing `line_id` must NOT be silently dropped as current.
    const malformedLoc: NoteLoc = {
      vault: VAULT,
      note: 'decisions/new.md',
      checksum: lineA.loc.checksum,
    };
    const malformed = evaluateCurrentState({
      line: makeLine(8, 'aaaaaaaaaaaa', { superseded_by: [malformedLoc] }),
      raw: '- [decision] Policy #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map(),
    });
    expect(malformed.state).toBe('unverifiable');

    // An undated successor is NEVER certified current (same rule as root).
    const undatedB = makeLine(10, 'bbbbbbbbbbbb', { category: 'supersedes' });
    delete undatedB.valid;
    delete undatedB.date;
    delete undatedB.written;
    const undatedSucc = evaluateCurrentState({
      line: makeLine(8, 'aaaaaaaaaaaa', {
        valid: { from: '2026-11-01' },
        superseded_by: [undatedB.loc],
      }),
      raw: '- [decision] Policy #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([loaded(undatedB, '- [supersedes] Undated replacement #stated')]),
    });
    expect(undatedSucc.state).toBe('unverifiable');
    expect(undatedSucc.successors).toEqual([]);
  });

  it('handles replacement cycles without producing any current recommended successor and bounds converging DAGs', () => {
    const locA = noteLoc(8, 'aaaaaaaaaaaa', VAULT, 'decisions/policy.md');
    const locB = noteLoc(9, 'bbbbbbbbbbbb', VAULT, 'decisions/policy.md');
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-11-01' },
      superseded_by: [locB],
    });
    const lineB = makeLine(9, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-11-05' },
      superseded_by: [locA],
    });
    const cycleResult = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Option A #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([loaded(lineB, '- [supersedes] Option B #stated (2026-11-05)')]),
    });
    expect(cycleResult.state).toBe('replaced');
    expect(cycleResult.cycleDetected).toBe(true);
    expect(cycleResult.ambiguous).toBe(true);
    // Cyclic node B must never be certified current.
    expect(cycleResult.successors.every((s) => s.state !== 'current')).toBe(true);

    // Bounded converging 40-node DAG (node i -> node i+1, node i+2): completes without exponential blowup.
    const count = 40;
    const dagLines: ObsLine[] = [];
    for (let i = 0; i < count; i += 1) {
      const id = String(i + 1).padStart(12, '0');
      const next: NoteLoc[] = [];
      if (i + 1 < count) {
        next.push(noteLoc(10 + i + 1, String(i + 2).padStart(12, '0'), VAULT, 'decisions/dag.md'));
      }
      if (i + 2 < count) {
        next.push(noteLoc(10 + i + 2, String(i + 3).padStart(12, '0'), VAULT, 'decisions/dag.md'));
      }
      dagLines.push(
        makeLine(
          10 + i,
          id,
          {
            category: i === 0 ? 'decision' : 'supersedes',
            valid: { from: '2026-11-01' },
            superseded_by: next,
          },
          VAULT,
          'decisions/dag.md',
        ),
      );
    }
    const dagNodes = new Map<string, ResolvedNode>(
      dagLines
        .slice(1)
        .map((l, idx) => loaded(l, `- [supersedes] Step ${String(idx + 2)} #stated (2026-11-01)`)),
    );
    const firstDagLine = dagLines[0];
    if (!firstDagLine) throw new Error('missing first DAG line');
    const start = performance.now();
    const dagResult = evaluateCurrentState({
      line: firstDagLine,
      raw: '- [decision] Step 1 #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: dagNodes,
    });
    expect(performance.now() - start).toBeLessThan(500);
    expect(dagResult.state).toBe('replaced');
    expect(dagResult.ambiguous).toBe(false);
    expect(dagResult.successors).toHaveLength(1);
    expect(dagResult.successors[0]?.body).toBe('Step 40');
  });

  it('distinguishes missing/incomplete data and revoked root access from a negative result', () => {
    const line = makeLine(8, 'aaaaaaaaaaaa');
    const raw = '- [decision] Keep cache TTL at 5m #stated (2026-11-01)';

    const failedLinks = evaluateCurrentState({
      line,
      raw,
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: {
        complete: false,
        error: new ApiError(503, 'internal', 'Server busy'),
        supersedes: [],
        contradicts: [],
      },
      nodes: new Map(),
    });
    expect(failedLinks.state).toBe('unverifiable');
    expect(failedLinks.retryable).toBe(true);

    const cutLine = evaluateCurrentState({
      line: { ...line, cut: true },
      raw,
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map(),
    });
    expect(cutLine.state).toBe('unverifiable');

    const undatedLine = { ...line };
    delete undatedLine.valid;
    const undated = evaluateCurrentState({
      line: undatedLine,
      raw: '- [note] Undated remark',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map(),
    });
    expect(undated.state).toBe('unverifiable');

    const pagedLinks = evaluateCurrentState({
      line,
      raw,
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: { complete: false, truncated: true, supersedes: [], contradicts: [] },
      nodes: new Map(),
    });
    expect(pagedLinks.state).toBe('unverifiable');

    const revokedRoot = evaluateCurrentState({
      line,
      raw,
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: ['org'],
      incoming: CLEAN_INCOMING,
      nodes: new Map(),
    });
    expect(revokedRoot.state).toBe('unverifiable');
    expect(revokedRoot.accessDenied).toBe(true);
    expect(revokedRoot.citations.hasAny).toBe(false);
    expect(revokedRoot.verifiedReadableKeys.size).toBe(0);
    expect(revokedRoot.successors).toEqual([]);
  });

  it('never certifies an expired decision (or expired terminal successor) current when raw is missing and only a future replacement exists', () => {
    const lineB = makeLine(10, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-06-01' },
    });
    const expiredA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-01-01', to: '2026-03-01' },
      superseded_by: [lineB.loc],
    });
    const rootRes = evaluateCurrentState({
      line: expiredA,
      raw: undefined,
      day: '2026-04-01',
      asOf: '2026-04-01',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([loaded(lineB, '- [supersedes] Future policy #stated (2026-06-01)')]),
    });
    expect(rootRes.state).toBe('unverifiable');
    expect(rootRes.reasons.some((r) => r.includes('2026-03-01'))).toBe(true);

    // Same for an expired terminal successor with unavailable raw and a future replacement C.
    const lineC = makeLine(12, 'cccccccccccc', {
      category: 'supersedes',
      valid: { from: '2026-06-01' },
    });
    const expiredTermB = makeLine(10, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-02-01', to: '2026-03-15' },
      superseded_by: [lineC.loc],
    });
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-01-01', to: '2026-02-01' },
      superseded_by: [expiredTermB.loc],
    });
    const termRes = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy v1 #stated (2026-01-01)',
      day: '2026-04-01',
      asOf: '2026-04-01',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map<string, ResolvedNode>([
        [
          lineLocKey(expiredTermB.loc),
          {
            status: 'loaded',
            loc: expiredTermB.loc,
            line: expiredTermB,
            raw: undefined,
            incoming: CLEAN_INCOMING,
          },
        ],
        loaded(lineC, '- [supersedes] Policy v3 #stated (2026-06-01)'),
      ]),
    });
    expect(termRes.state).toBe('replaced');
    expect(termRes.ambiguous).toBe(true);
    expect(termRes.successors).toHaveLength(1);
    expect(termRes.successors[0]?.state).toBe('unverifiable');
  });

  it('evaluates outgoing contradictions on terminal successors just like on the root', () => {
    const lineD = makeLine(15, 'dddddddddddd', {
      category: 'decision',
      valid: { from: '2026-11-01' },
    });
    const lineB = makeLine(10, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-11-15' },
      pointers: [
        {
          type: 'contradicts',
          target: 'decisions/policy.md',
          line_id: 'dddddddddddd',
          resolved: true,
        },
      ],
    });
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-11-01', to: '2026-11-15' },
      superseded_by: [lineB.loc],
    });
    const res = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Old choice #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([
        loaded(lineB, '- [supersedes] Disputed successor #stated (2026-11-15)'),
        loaded(lineD, '- [decision] Active target #stated (2026-11-01)'),
      ]),
      outgoingContradictions: new Map([
        [
          outgoingContradictionKey(lineB.loc, 'decisions/policy.md', 'dddddddddddd'),
          loaded(lineD, '- [decision] Active target #stated (2026-11-01)')[1],
        ],
      ]),
    });
    expect(res.state).toBe('replaced');
    expect(res.successors).toHaveLength(1);
    expect(res.successors[0]?.state).toBe('disputed');
    expect(res.successors[0]?.conflicts).toHaveLength(1);
  });

  it('never clears a contradiction using a cut replacement, never disputes an undated root, and propagates nested retry info', () => {
    const lineA = makeLine(8, 'aaaaaaaaaaaa', { valid: { from: '2026-11-01' } });
    const locD = noteLoc(15, 'dddddddddddd', VAULT, 'decisions/review.md');
    const locE = noteLoc(16, 'eeeeeeeeeeee', VAULT, 'decisions/review.md');
    const lineD = makeLine(
      15,
      'dddddddddddd',
      {
        category: 'contradiction',
        valid: { from: '2026-11-10', to: '2026-11-15' },
        superseded_by: [locE],
      },
      VAULT,
      'decisions/review.md',
    );
    const cutE = makeLine(
      16,
      'eeeeeeeeeeee',
      {
        category: 'supersedes',
        cut: true,
        valid: { from: '2026-11-15' },
      },
      VAULT,
      'decisions/review.md',
    );

    // S2: cut replacement E cannot clear contradiction D -> unverifiable (never current).
    const cutRes = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: { complete: true, supersedes: [], contradicts: [locD] },
      nodes: new Map([
        loaded(lineD, '- [contradiction] Dispute #stated (2026-11-10)'),
        loaded(cutE, '- [supersedes] Cut resolution #stated (2026-11-15)'),
      ]),
    });
    expect(cutRes.state).toBe('unverifiable');

    // S3: undated root with an active contradiction -> unverifiable (never disputed).
    const undatedRoot = makeLine(8, 'aaaaaaaaaaaa');
    delete undatedRoot.valid;
    const undatedDispute = evaluateCurrentState({
      line: undatedRoot,
      raw: '- [decision] Undated #stated',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: { complete: true, supersedes: [], contradicts: [locD] },
      nodes: new Map([
        loaded(
          makeLine(
            15,
            'dddddddddddd',
            { category: 'contradiction', valid: { from: '2026-11-10' } },
            VAULT,
            'decisions/review.md',
          ),
          '- [contradiction] Dispute #stated (2026-11-10)',
        ),
      ]),
    });
    expect(undatedDispute.state).toBe('unverifiable');
    expect(undatedDispute.conflicts).toEqual([]);

    // S4: nested 429 on contradiction D's replacement E preserves retryable + Retry-After: 60.
    const nestedRetry = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: { complete: true, supersedes: [], contradicts: [locD] },
      nodes: new Map<string, ResolvedNode>([
        loaded(
          makeLine(
            15,
            'dddddddddddd',
            { category: 'contradiction', valid: { from: '2026-11-10' } },
            VAULT,
            'decisions/review.md',
          ),
          '- [contradiction] Dispute #stated (2026-11-10)',
          { complete: true, supersedes: [locE], contradicts: [] },
        ),
        [
          lineLocKey(locE),
          {
            status: 'error',
            error: new ApiError(429, 'refused', 'Slow down', undefined, undefined, 60),
            reason: 'Slow down',
          },
        ],
      ]),
    });
    expect(nestedRetry.state).toBe('unverifiable');
    expect(nestedRetry.retryable).toBe(true);
    expect(nestedRetry.retryError?.retryAfter).toBe(60);
  });

  it('does not abort a shared cachedLinksCall when a signal-bearing consumer aborts while an untracked consumer still awaits it', async () => {
    let resolveFetch!: (val: { more: boolean; edges: never[] }) => void;
    let underlyingAborted = false;
    const api = {
      call: (_tool: unknown, _args: unknown, options?: { signal?: AbortSignal }) => {
        options?.signal?.addEventListener('abort', () => {
          underlyingAborted = true;
        });
        return new Promise<{ more: boolean; edges: never[] }>((resolve) => {
          resolveFetch = resolve;
        });
      },
    } as unknown as ApiClient;
    const cache: LinksCache = new Map();
    const args = {
      vault: VAULT,
      note: 'decisions/policy.md',
      line_id: 'aaaaaaaaaaaa',
      kind: ['relation' as const],
      direction: 'in' as const,
      limit: 20,
      verbosity: 'detailed' as const,
    };

    const pNoSignal = cachedLinksCall(api, cache, args);
    const controller = new AbortController();
    const pWithSignal = cachedLinksCall(api, cache, args, { signal: controller.signal });
    controller.abort();
    await expect(pWithSignal).rejects.toThrow(/Aborted/);
    expect(underlyingAborted).toBe(false);

    resolveFetch({ more: false, edges: [] });
    await expect(pNoSignal).resolves.toEqual({ more: false, edges: [] });
  });

  it('rejects incomplete future nodes, prevents expired lines from becoming disputed or withdrawn on missing data, and strips raw error paths', () => {
    const futureB = makeLine(10, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      cut: true,
      valid: { from: '2026-06-01' },
    });
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-01-01', to: '2026-06-01' },
      superseded_by: [futureB.loc],
    });

    // S1: cut future replacement prevents Current certification and withholds preview.
    const cutFuture = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy #stated (2026-01-01)',
      day: '2026-04-01',
      asOf: '2026-04-01',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([loaded(futureB, '- [supersedes] Cut future #stated (2026-06-01)')]),
    });
    expect(cutFuture.state).toBe('unverifiable');
    expect(cutFuture.upcoming).toEqual([]);

    // S1: future replacement whose links returned 429 preserves Retry-After: 60.
    const rateLimitedFutureB = makeLine(10, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-06-01' },
    });
    const rateLimitedFuture = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy #stated (2026-01-01)',
      day: '2026-04-01',
      asOf: '2026-04-01',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([
        loaded(rateLimitedFutureB, '- [supersedes] Rate-limited future #stated (2026-06-01)', {
          complete: false,
          error: new ApiError(429, 'refused', 'Slow down on secret.md', undefined, undefined, 60),
          supersedes: [],
          contradicts: [],
        }),
      ]),
    });
    expect(rateLimitedFuture.state).toBe('unverifiable');
    expect(rateLimitedFuture.upcoming).toEqual([]);
    expect(rateLimitedFuture.retryable).toBe(true);
    expect(rateLimitedFuture.retryError?.retryAfter).toBe(60);
    expect(JSON.stringify(rateLimitedFuture.reasons)).not.toContain('secret.md');

    // S2: expired decision with missing raw + future replacement + active contradiction -> unverifiable, NOT disputed.
    const locD = noteLoc(15, 'dddddddddddd', VAULT, 'decisions/review.md');
    const lineD = makeLine(
      15,
      'dddddddddddd',
      { category: 'contradiction', valid: { from: '2026-02-01' } },
      VAULT,
      'decisions/review.md',
    );
    const expiredWithConflict = evaluateCurrentState({
      line: makeLine(8, 'aaaaaaaaaaaa', {
        valid: { from: '2026-01-01', to: '2026-03-01' },
        superseded_by: [rateLimitedFutureB.loc],
      }),
      raw: undefined,
      day: '2026-04-01',
      asOf: '2026-04-01',
      readableVaults: [VAULT],
      incoming: { complete: true, supersedes: [], contradicts: [locD] },
      nodes: new Map([
        loaded(rateLimitedFutureB, '- [supersedes] Future #stated (2026-06-01)'),
        loaded(lineD, '- [contradiction] Dispute #stated (2026-02-01)'),
      ]),
    });
    expect(expiredWithConflict.state).toBe('unverifiable');
    expect(expiredWithConflict.conflicts).toEqual([]);

    // S3: valid.to <= day with missing raw, no superseded_by, and failed incoming links -> unverifiable, NOT withdrawn.
    const failedEndCheck = evaluateCurrentState({
      line: makeLine(8, 'aaaaaaaaaaaa', {
        valid: { from: '2026-01-01', to: '2026-03-01' },
      }),
      raw: undefined,
      day: '2026-04-01',
      asOf: '2026-04-01',
      readableVaults: [VAULT],
      incoming: {
        complete: false,
        error: new ApiError(503, 'internal', 'Server busy'),
        supersedes: [],
        contradicts: [],
      },
      nodes: new Map(),
    });
    expect(failedEndCheck.state).toBe('unverifiable');
    expect(failedEndCheck.retryable).toBe(true);

    // S7: failed external read message containing a path never leaks into evaluation reasons.
    const secretErr = evaluateCurrentState({
      line: makeLine(8, 'aaaaaaaaaaaa', {
        valid: { from: '2026-01-01' },
        superseded_by: [noteLoc(9, '999999999999', VAULT, 'decisions/restricted-plan.md')],
      }),
      raw: '- [decision] Policy #stated (2026-01-01)',
      day: '2026-04-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map<string, ResolvedNode>([
        [
          lineLocKey(noteLoc(9, '999999999999', VAULT, 'decisions/restricted-plan.md')),
          {
            status: 'error',
            error: new ApiError(503, 'internal', 'Failed reading decisions/restricted-plan.md'),
            reason: 'Failed reading decisions/restricted-plan.md',
          },
        ],
      ]),
    });
    expect(secretErr.state).toBe('unverifiable');
    expect(secretErr.retryable).toBe(true);
    expect(JSON.stringify(secretErr.reasons)).not.toContain('restricted-plan.md');
  });

  it('requires verified incoming links on a contradiction replacement, honors raw text over valid.to, guards future withdrawn lines, tracks replacementChecksIncomplete, and enforces MAX_CHAIN_NODES directly', () => {
    const lineA = makeLine(8, 'aaaaaaaaaaaa', { valid: { from: '2026-11-01' } });
    const locD = noteLoc(15, 'dddddddddddd', VAULT, 'decisions/review.md');
    const locE = noteLoc(16, 'eeeeeeeeeeee', VAULT, 'decisions/review.md');
    const lineD = makeLine(
      15,
      'dddddddddddd',
      { category: 'contradiction', valid: { from: '2026-11-10' }, superseded_by: [locE] },
      VAULT,
      'decisions/review.md',
    );
    const lineE = makeLine(
      16,
      'eeeeeeeeeeee',
      { category: 'supersedes', valid: { from: '2026-11-15' } },
      VAULT,
      'decisions/review.md',
    );

    // B5: loaded replacement E with failed links(E) (503 Retry-After: 60) cannot clear D.
    const failedReplLinks = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: { complete: true, supersedes: [], contradicts: [locD] },
      nodes: new Map([
        loaded(lineD, '- [contradiction] Dispute #stated (2026-11-10)'),
        loaded(lineE, '- [supersedes] Unverified resolution #stated (2026-11-15)', {
          complete: false,
          error: new ApiError(503, 'internal', 'Busy', undefined, undefined, 60),
          supersedes: [],
          contradicts: [],
        }),
      ]),
    });
    expect(failedReplLinks.state).toBe('unverifiable');
    expect(failedReplLinks.retryable).toBe(true);
    expect(failedReplLinks.retryError?.retryAfter).toBe(60);
    // S6: contradiction-only failure must NOT mark replacementChecksIncomplete true.
    expect(failedReplLinks.replacementChecksIncomplete).toBe(false);

    // S1: raw text WITHOUT @effective end must NOT promote valid.to <= day to Withdrawn.
    const contraryRaw = evaluateCurrentState({
      line: makeLine(8, 'aaaaaaaaaaaa', { valid: { from: '2026-01-01', to: '2026-03-01' } }),
      raw: '- [decision] Keep logs #stated (2026-01-01)',
      day: '2026-04-01',
      asOf: '2026-04-01',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map(),
    });
    expect(contraryRaw.state).toBe('unverifiable');

    // S2: future [withdrawn] line is notYetEffective (unverifiable), never prematurely Withdrawn.
    const futureWithdrawn = evaluateCurrentState({
      line: makeLine(8, 'aaaaaaaaaaaa', {
        category: 'withdrawn',
        valid: { from: '2026-06-01' },
      }),
      raw: '- [withdrawn] Retracted later #stated (2026-06-01)',
      day: '2026-04-01',
      asOf: '2026-04-01',
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map(),
    });
    expect(futureWithdrawn.state).toBe('unverifiable');
    expect(futureWithdrawn.notYetEffective).toBe(true);

    // N1: pure evaluateCurrentState enforces MAX_CHAIN_NODES=40 directly even without walkTruncated.
    const chainLen = 60;
    const chainLines: ObsLine[] = [];
    for (let i = 0; i < chainLen; i += 1) {
      const id = String(i + 1).padStart(12, '0');
      const next =
        i + 1 < chainLen
          ? [noteLoc(10 + i + 1, String(i + 2).padStart(12, '0'), VAULT, 'decisions/long.md')]
          : [];
      chainLines.push(
        makeLine(
          10 + i,
          id,
          {
            category: i === 0 ? 'decision' : 'supersedes',
            valid: { from: '2026-11-01' },
            superseded_by: next,
          },
          VAULT,
          'decisions/long.md',
        ),
      );
    }
    const chainNodes = new Map<string, ResolvedNode>(
      chainLines
        .slice(1)
        .map((l, idx) => loaded(l, `- [supersedes] Step ${String(idx + 2)} #stated (2026-11-01)`)),
    );
    const firstChain = chainLines[0];
    if (!firstChain) throw new Error('missing first chain line');
    const capped = evaluateCurrentState({
      line: firstChain,
      raw: '- [decision] Step 1 #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: chainNodes,
    });
    expect(capped.state).toBe('replaced');
    expect(capped.ambiguous).toBe(true);
    expect(capped.replacementChecksIncomplete).toBe(true);
    expect(capped.successors.some((s) => s.body === 'Step 60')).toBe(false);
  });

  it('enforces shared Retry-After cooldown across repeated cachedLinksCall consumers (S8)', async () => {
    let calls = 0;
    const api = {
      call: () => {
        calls += 1;
        return Promise.reject(new ApiError(429, 'refused', 'Slow down', undefined, undefined, 60));
      },
    } as unknown as ApiClient;
    const cache: LinksCache = new Map();
    const args = {
      vault: VAULT,
      note: 'decisions/policy.md',
      line_id: 'aaaaaaaaaaaa',
      kind: ['relation' as const],
      direction: 'in' as const,
      limit: 20,
      verbosity: 'detailed' as const,
    };

    await expect(cachedLinksCall(api, cache, args, { visitId: 0 })).rejects.toMatchObject({
      status: 429,
      retryAfter: 60,
    });
    expect(calls).toBe(1);

    // Second consumer (even with a different visitId) must hit the shared cooldown without calling server.
    await expect(cachedLinksCall(api, cache, args, { visitId: 1 })).rejects.toMatchObject({
      status: 429,
    });
    expect(calls).toBe(1);
  });

  it('does not evict a newer cachedLinksCall when an earlier aborted request rejects', async () => {
    let callCount = 0;
    let rejectFirst!: (err: unknown) => void;
    let resolveSecond!: (val: { more: boolean; edges: never[] }) => void;
    const api = {
      call: () => {
        callCount += 1;
        if (callCount === 1) {
          return new Promise<{ more: boolean; edges: never[] }>((_resolve, reject) => {
            rejectFirst = reject;
          });
        }
        return new Promise<{ more: boolean; edges: never[] }>((resolve) => {
          resolveSecond = resolve;
        });
      },
    } as unknown as ApiClient;

    const cache: LinksCache = new Map();
    const args = {
      vault: VAULT,
      note: 'decisions/policy.md',
      line_id: 'aaaaaaaaaaaa',
      kind: ['relation' as const],
      direction: 'in' as const,
      limit: 20,
      verbosity: 'detailed' as const,
    };

    const c1 = new AbortController();
    const p1 = cachedLinksCall(api, cache, args, { signal: c1.signal });
    c1.abort();
    await expect(p1).rejects.toThrow(/Aborted/);

    // Start P2 with identical args before P1's underlying fetch rejects with AbortError.
    const c2 = new AbortController();
    const p2 = cachedLinksCall(api, cache, args, { signal: c2.signal });
    rejectFirst(new DOMException('Aborted', 'AbortError'));
    await Promise.resolve();

    // A third consumer must share P2 rather than starting P3.
    const p3 = cachedLinksCall(api, cache, args);
    expect(callCount).toBe(2);

    resolveSecond({ more: false, edges: [] });
    await expect(p2).resolves.toEqual({ more: false, edges: [] });
    await expect(p3).resolves.toEqual({ more: false, edges: [] });
  });
});

// The adjudicator's remaining points for #970 that the pure helpers decide.
describe('missing data is never a negative result (verdict B3, S1, S6)', () => {
  const REVIEW = 'decisions/review.md';
  const DAY = '2026-12-01';
  const lineA = makeLine(8, 'aaaaaaaaaaaa');
  const rawA = '- [decision] 30 days #stated (2026-11-01)';
  const locD = noteLoc(15, 'dddddddddddd', VAULT, REVIEW);
  const locE = noteLoc(16, 'eeeeeeeeeeee', VAULT, REVIEW);
  const rawD = '- [contradiction] Legal rejected 30 days #stated (2026-11-10)';

  function rootWith(nodes: Map<string, ResolvedNode>, readableVaults = [VAULT]) {
    return evaluateCurrentState({
      line: lineA,
      raw: rawA,
      day: DAY,
      asOf: undefined,
      readableVaults,
      incoming: { complete: true, supersedes: [], contradicts: [locD] },
      nodes,
    });
  }

  // D contradicts A. D's recorded end (2026-11-20) is not written on D: the server
  // derived it from D's replacement E.
  function contradictionReplacedBy(replacement: NoteLoc): ObsLine {
    return makeLine(
      15,
      'dddddddddddd',
      {
        category: 'contradiction',
        valid: { from: '2026-11-10', to: '2026-11-20' },
        superseded_by: [replacement],
      },
      VAULT,
      REVIEW,
    );
  }
  const lineE = makeLine(
    16,
    'eeeeeeeeeeee',
    { category: 'supersedes', valid: { from: '2026-11-20' } },
    VAULT,
    REVIEW,
  );
  const rawE = '- [supersedes] Legal cleared 30 days #stated (2026-11-20)';

  it('lets only a read replacement end a contradiction: one that is missing, refused or failed leaves the line unverifiable, never current (B3)', () => {
    const lineD = contradictionReplacedBy(locE);

    // The control: E is read, whole and in effect, so the contradiction has stopped.
    const resolved = rootWith(new Map([loaded(lineD, rawD), loaded(lineE, rawE)]));
    expect(resolved.state).toBe('current');

    const unread: Array<[string, ResolvedNode | undefined]> = [
      ['never loaded', undefined],
      ['read refused or not found (403/404)', { status: 'hidden' }],
      [
        'links refused after the read (403)',
        {
          status: 'loaded',
          loc: lineE.loc,
          line: lineE,
          raw: rawE,
          incoming: { complete: false, accessDenied: true, supersedes: [], contradicts: [] },
        },
      ],
      ['read failed (503)', { status: 'error', error: new ApiError(503, 'internal', 'Busy') }],
    ];
    for (const [what, node] of unread) {
      const nodes = new Map<string, ResolvedNode>([loaded(lineD, rawD)]);
      if (node) nodes.set(lineLocKey(locE), node);
      const result = rootWith(nodes);
      expect(result.state, what).toBe('unverifiable');
      expect(result.conflicts, what).toEqual([]);
      expect(result.reasons, what).toContain(
        'Could not verify whether a contradicting line is still active.',
      );
    }
    // Only the failed read can be tried again.
    const failed = new Map<string, ResolvedNode>([loaded(lineD, rawD)]);
    failed.set(lineLocKey(locE), { status: 'error', error: new ApiError(503, 'internal', 'Busy') });
    expect(rootWith(failed).retryable).toBe(true);
    const refused = new Map<string, ResolvedNode>([loaded(lineD, rawD)]);
    refused.set(lineLocKey(locE), { status: 'hidden' });
    expect(rootWith(refused).retryable).toBe(false);

    // A replacement in a vault outside the caller's access is no better known.
    const outside = noteLoc(16, 'eeeeeeeeeeee', 'private', REVIEW);
    const elsewhere = rootWith(new Map([loaded(contradictionReplacedBy(outside), rawD)]));
    expect(elsewhere.state).toBe('unverifiable');
  });

  it('does not call a line disputed by a contradiction whose recorded end nothing explains (S1)', () => {
    const noSuccessor = (overrides: Partial<ObsLine>) =>
      makeLine(15, 'dddddddddddd', { category: 'contradiction', ...overrides }, VAULT, REVIEW);

    // Ended on record before the day, with no end of its own in its text and no replacement.
    const expired = rootWith(
      new Map([loaded(noSuccessor({ valid: { from: '2026-11-10', to: '2026-11-20' } }), rawD)]),
    );
    expect(expired.state).toBe('unverifiable');
    expect(expired.conflicts).toEqual([]);
    expect(expired.reasons).toContain(
      'Could not verify whether a contradicting line is still active.',
    );

    // Still open: disputed.
    const open = rootWith(new Map([loaded(noSuccessor({ valid: { from: '2026-11-10' } }), rawD)]));
    expect(open.state).toBe('disputed');
    // An end that has not come yet: disputed on the day.
    const later = rootWith(
      new Map([loaded(noSuccessor({ valid: { from: '2026-11-10', to: '2026-12-20' } }), rawD)]),
    );
    expect(later.state).toBe('disputed');
    // Its own written end: stopped, and the line is current.
    const ended = rootWith(
      new Map([
        loaded(
          noSuccessor({ valid: { from: '2026-11-10', to: '2026-11-20' } }),
          '- [contradiction] @effective[2026-11-10,2026-11-20) Legal rejected 30 days #stated (2026-11-10)',
        ),
      ]),
    );
    expect(ended.state).toBe('current');
  });

  it('keeps cut records and incomplete, truncated, cut or malformed links out of the verified lines the panel may open (S6)', () => {
    const locF = noteLoc(9, 'ffffffffffff', VAULT, 'decisions/next.md');
    const future = (overrides: Partial<ObsLine> = {}) =>
      makeLine(
        9,
        'ffffffffffff',
        { category: 'supersedes', valid: { from: '2027-01-01' }, ...overrides },
        VAULT,
        'decisions/next.md',
      );
    const rawF = '- [supersedes] 45 days from next year #stated (2027-01-01)';
    const root = makeLine(8, 'aaaaaaaaaaaa', { superseded_by: [locF] });
    const evaluate = (node: [string, ResolvedNode]) =>
      evaluateCurrentState({
        line: root,
        raw: rawA,
        day: DAY,
        asOf: undefined,
        readableVaults: [VAULT],
        incoming: CLEAN_INCOMING,
        nodes: new Map([node]),
      });
    const key = lineLocKey(locF);

    const whole = evaluate(loaded(future(), rawF));
    expect(whole.state).toBe('current');
    expect(whole.verifiedReadableKeys.has(key)).toBe(true);
    expect(whole.upcoming.map((u) => u.target.body)).toEqual(['45 days from next year']);
    expect([...whole.verifiedSuccessors]).toEqual([[lineLocKey(root.loc), [locF]]]);

    const partial: Array<[string, [string, ResolvedNode]]> = [
      ['a cut record', loaded(future({ cut: true }), rawF)],
      ['a cut location', loaded(future({ loc: { ...locF, cut: true } }), rawF)],
      [
        'links past the page cap',
        loaded(future(), rawF, {
          complete: false,
          truncated: true,
          supersedes: [],
          contradicts: [],
        }),
      ],
      [
        'links cut by the server',
        loaded(future(), rawF, { complete: false, cut: true, supersedes: [], contradicts: [] }),
      ],
      [
        'a link with no line id',
        loaded(future(), rawF, {
          complete: false,
          malformedEdges: 1,
          supersedes: [],
          contradicts: [],
        }),
      ],
      [
        'links not completed',
        loaded(future(), rawF, { complete: false, supersedes: [], contradicts: [] }),
      ],
    ];
    for (const [what, node] of partial) {
      const result = evaluate(node);
      expect(result.state, what).toBe('unverifiable');
      expect(result.verifiedReadableKeys.has(key), what).toBe(false);
      expect([...result.verifiedReadableKeys], what).toEqual([lineLocKey(root.loc)]);
      expect(result.upcoming, what).toEqual([]);
      expect([...result.verifiedSuccessors], what).toEqual([]);
    }
  });

  it('lists the replacements that only incoming links name, for the line and for each verified line after it (S5)', () => {
    const V3 = 'decisions/policy-v3.md';
    const V4 = 'decisions/policy-v4.md';
    const locC = noteLoc(8, 'cccccccccccc', VAULT, V3);
    const locD = noteLoc(8, 'dddddddddddd', VAULT, V4);
    const lineB = makeLine(9, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-11-15' },
      pointers: [{ type: 'supersedes', target: 'Policy', line_id: 'aaaaaaaaaaaa', resolved: true }],
    });
    const lineC = makeLine(
      8,
      'cccccccccccc',
      { category: 'supersedes', valid: { from: '2026-11-20' } },
      VAULT,
      V3,
    );
    const lineD = makeLine(
      8,
      'dddddddddddd',
      { category: 'supersedes', valid: { from: '2026-11-25' } },
      VAULT,
      V4,
    );
    const rawC = '- [supersedes] 365 days #stated (2026-11-20)';
    const rawD = '- [supersedes] 400 days #stated (2026-11-25)';
    // No record names its replacement: B's is on links(B), C's on links(C).
    const linkedTo = (loc: NoteLoc): IncomingLinkSummary => ({
      complete: true,
      supersedes: [loc],
      contradicts: [],
    });
    const result = evaluateCurrentState({
      line: lineB,
      raw: '- [supersedes] 90 days #stated (2026-11-15)',
      day: DAY,
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: linkedTo(locC),
      nodes: new Map([loaded(lineC, rawC, linkedTo(locD)), loaded(lineD, rawD)]),
    });
    expect(result.state).toBe('replaced');
    expect(result.successors.map((s) => s.body)).toEqual(['400 days']);
    expect(lineB.superseded_by).toBeUndefined();
    expect(lineC.superseded_by).toBeUndefined();
    expect([...result.verifiedSuccessors]).toEqual([
      [lineLocKey(lineB.loc), [lineC.loc]],
      [lineLocKey(lineC.loc), [lineD.loc]],
    ]);

    // A replacement that could not be read is in no list.
    const unread = evaluateCurrentState({
      line: lineB,
      raw: '- [supersedes] 90 days #stated (2026-11-15)',
      day: DAY,
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: linkedTo(locC),
      nodes: new Map<string, ResolvedNode>([
        loaded(lineC, rawC, linkedTo(locD)),
        [lineLocKey(locD), { status: 'hidden' }],
      ]),
    });
    expect([...unread.verifiedSuccessors]).toEqual([[lineLocKey(lineB.loc), [lineC.loc]]]);

    // A refused root lists none.
    const denied = evaluateCurrentState({
      line: lineB,
      raw: undefined,
      day: DAY,
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: { complete: false, accessDenied: true, supersedes: [locC], contradicts: [] },
      nodes: new Map([loaded(lineC, rawC)]),
    });
    expect([...denied.verifiedSuccessors]).toEqual([]);
  });
});

describe('redactRead (verdict S3)', () => {
  const NOTE = 'decisions/policy.md';
  const FILE = [
    '---',
    'title: Policy',
    'type: decision',
    '---',
    '# Policy',
    '',
    '## Observations',
    '- [decision] Line eight #stated (2026-11-01)',
    '- [decision] Line nine #stated (2026-11-01)',
    '- [decision] Line ten, first half',
    '  and its second half #stated (2026-11-01)',
    '- [decision] Line twelve #stated (2026-11-01)',
  ];
  const eight = makeLine(8, '888888888888');
  const nine = makeLine(9, '999999999999');
  const ten = obsLine({
    ...makeLine(10, 'aaaaaaaaaa10'),
    loc: { ...noteLoc(10, 'aaaaaaaaaa10', VAULT, NOTE), lines: [10, 11] },
  });
  const twelve = makeLine(12, 'bbbbbbbbbb12');
  const filter = (...denied: ObsLine[]) => ({
    readableVaults: [VAULT],
    knownLines: new Map(),
    verifiedKeys: undefined,
    deniedKeys: new Set(denied.map((l) => lineLocKey(l.loc))),
  });
  /** A read of file lines `from` to `to`, as the server answers a span (or the whole note). */
  function read(from: number, to: number, whole = false): ReadResult {
    const lines = [eight, nine, ten, twelve].filter((l) => {
      const at = l.loc.lines?.[0] ?? 0;
      return at >= from && at <= to;
    });
    return {
      loc: {
        vault: VAULT,
        note: NOTE,
        checksum: CHECKSUM,
        ...(whole ? {} : { lines: [from, to] as [number, number] }),
      },
      text: FILE.slice(from - 1, to).join('\n'),
      truncated: false,
      lines,
    };
  }
  const textLines = (res: ReadResult) => res.text.split('\n');

  it('empties the refused line of a whole-note answer and leaves line 1 alone', () => {
    const out = redactRead(read(1, 12, true), filter(eight));
    const expected = [...FILE];
    expected[7] = '';
    expect(textLines(out)).toEqual(expected);
    expect(out.text).not.toContain('Line eight');
    expect(textLines(out)[0]).toBe('---');
    expect(out.lines?.map((l) => l.loc.line_id)).toEqual([
      '999999999999',
      'aaaaaaaaaa10',
      'bbbbbbbbbb12',
    ]);
  });

  it('empties the refused line of a ranged answer by the span the answer covers', () => {
    // The span starts on its first observation.
    const exact = redactRead(read(8, 12), filter(nine));
    expect(textLines(exact)).toEqual([FILE[7], '', FILE[9], FILE[10], FILE[11]]);

    // The span starts above its first observation: the offset is the span's, not line 8's.
    const above = redactRead(read(6, 9), filter(nine));
    expect(textLines(above)).toEqual(['', '## Observations', FILE[7], '']);
    expect(above.text).not.toContain('Line nine');

    // The span starts below the note's first observation.
    const below = redactRead(read(9, 12), filter(twelve));
    expect(textLines(below)).toEqual([FILE[8], FILE[9], FILE[10], '']);
  });

  it('empties every line of a refused observation that spans two, in both kinds of answer', () => {
    for (const res of [read(1, 12, true), read(9, 12)]) {
      const out = redactRead(res, filter(ten));
      expect(out.text).not.toContain('Line ten');
      expect(out.text).not.toContain('second half');
      expect(out.text).toContain('Line nine');
      expect(out.text).toContain('Line twelve');
      expect(textLines(out)).toHaveLength(textLines(res).length);
    }
  });

  it('returns the answer itself when nothing in it is refused', () => {
    const res = read(1, 12, true);
    expect(redactRead(res, filter())).toBe(res);
  });

  it('adds a verified replacement that only an incoming link names, and never a refused one (S5)', () => {
    const elsewhere = noteLoc(8, 'cccccccccccc', VAULT, 'decisions/policy-v3.md');
    const refusedLoc = noteLoc(8, 'dddddddddddd', VAULT, 'decisions/policy-v4.md');
    const verifiedSuccessors = new Map([[lineLocKey(nine.loc), [elsewhere, refusedLoc]]]);
    const res = read(1, 12, true);
    const out = redactRead(res, {
      ...filter(),
      deniedKeys: new Set([lineLocKey(refusedLoc)]),
      verifiedSuccessors,
    });
    const by = (id: string) => out.lines?.find((l) => l.loc.line_id === id)?.superseded_by;
    expect(by('999999999999')).toEqual([elsewhere]);
    expect(by('888888888888')).toBeUndefined();
    expect(out.text).toBe(res.text);
    // Already on the record: listed once.
    const recorded: ReadResult = {
      ...res,
      lines: (res.lines ?? []).map((l) =>
        l.loc.line_id === '999999999999' ? { ...l, superseded_by: [elsewhere] } : l,
      ),
    };
    const same = redactRead(recorded, {
      ...filter(),
      verifiedKeys: new Set([lineLocKey(elsewhere)]),
      verifiedSuccessors: new Map([[lineLocKey(nine.loc), [elsewhere]]]),
    });
    expect(same).toBe(recorded);
  });
});

describe('refusedKeys (verdict B5)', () => {
  const key = (note: string, id: string, vault = VAULT) => lineLocKey({ vault, note, line_id: id });
  const candidates = [
    key('decisions/policy.md', 'aaaaaaaaaaaa'),
    key('decisions/policy-v3.md', 'cccccccccccc'),
    key('decisions/policy-v3.md', 'dddddddddddd'),
    key('decisions/policy-v3.md', 'eeeeeeeeeeee', 'org'),
  ];

  it('names the one line a refused request was about, known before or not', () => {
    expect(
      refusedKeys({ vault: VAULT, note: 'decisions/policy.md', line_id: '111111111111' }, []),
    ).toEqual([key('decisions/policy.md', '111111111111')]);
  });

  it('names every candidate line of a refused note, by path and vault', () => {
    expect(refusedKeys({ vault: VAULT, note: 'decisions/policy-v3.md' }, candidates)).toEqual([
      key('decisions/policy-v3.md', 'cccccccccccc'),
      key('decisions/policy-v3.md', 'dddddddddddd'),
    ]);
    expect(refusedKeys({ vault: VAULT, note: './decisions/policy-v3' }, candidates)).toHaveLength(
      2,
    );
    expect(refusedKeys({ note: 'decisions/policy-v3.md' }, candidates)).toHaveLength(3);
  });

  it('names nothing for a title, an unknown note or no note at all', () => {
    expect(refusedKeys({ vault: VAULT, note: 'Policy v3' }, candidates)).toEqual([]);
    expect(refusedKeys({ vault: VAULT, note: 'decisions/other.md' }, candidates)).toEqual([]);
    expect(refusedKeys({ vault: VAULT }, candidates)).toEqual([]);
  });
});

describe('withdrawnBy: what a refused request takes off the screen', () => {
  const OPEN = 'decisions/policy.md';
  const OTHER = 'decisions/policy-v3.md';
  const key = (note: string, id: string) => lineLocKey({ vault: VAULT, note, line_id: id });
  const known: KnownLineMap = new Map(
    [makeLine(8, 'aaaaaaaaaaaa'), makeLine(9, 'bbbbbbbbbbbb'), makeLine(12, 'cccccccccccc')].map(
      (line) => [lineLocKey(line.loc), { line, raw: undefined }],
    ),
  );
  const verified = [key(OPEN, 'aaaaaaaaaaaa'), key(OTHER, 'dddddddddddd')];
  const open = { asked: { note: 'Policy', vault: undefined }, vault: VAULT, path: OPEN };
  const lines = (...ids: string[]) => ({ keys: ids.map((id) => key(OPEN, id)), note: false });

  it.each([
    ['a span holding one line', { note: OPEN, vault: VAULT, lines: [9, 9] }, lines('bbbbbbbbbbbb')],
    [
      'a span holding two lines',
      { note: OPEN, vault: VAULT, lines: [9, 400] },
      lines('bbbbbbbbbbbb', 'cccccccccccc'),
    ],
    ['a span holding no line read', { note: OPEN, vault: VAULT, lines: [20, 40] }, lines()],
    ['the note as a whole', { note: OPEN, vault: VAULT }, { keys: [], note: true }],
    ['the note as a whole, with no vault', { note: `./${OPEN}` }, { keys: [], note: true }],
    ['the note as its own readings ask for it', { note: 'Policy' }, { keys: [], note: true }],
    [
      'one line by its id',
      { note: OPEN, vault: VAULT, line_id: 'bbbbbbbbbbbb' },
      lines('bbbbbbbbbbbb'),
    ],
    [
      'a span of another note',
      { note: OTHER, vault: VAULT, lines: [8, 8] },
      { keys: [key(OTHER, 'dddddddddddd')], note: false },
    ],
    [
      'another note as a whole',
      { note: OTHER, vault: VAULT },
      { keys: [key(OTHER, 'dddddddddddd')], note: false },
    ],
    ['the same path in another vault', { note: OPEN, vault: 'org' }, lines()],
    ['a title that is not the one asked for', { note: 'Policy v3', vault: VAULT }, lines()],
    ['no note at all', { vault: VAULT }, lines()],
  ] as const)('a refused read of %s', (_what, target, expected) => {
    expect(withdrawnBy(target, open, known, verified)).toEqual(expected);
  });
});

describe('withdrawnBy: a refused request that names the open note by another address', () => {
  const OPEN = 'decisions/policy.md';
  const OTHER = 'decisions/policy-v3.md';
  const key = (note: string, id: string) => lineLocKey({ vault: VAULT, note, line_id: id });
  // B replaces A, a line of the same note, and says so by the title a pointer has.
  const known: KnownLineMap = new Map(
    [
      makeLine(8, 'aaaaaaaaaaaa'),
      makeLine(9, 'bbbbbbbbbbbb', {
        pointers: [
          {
            type: 'supersedes',
            target: 'Policy as pointed',
            line_id: 'aaaaaaaaaaaa',
            resolved: true,
          },
          { type: 'supersedes', target: 'Older policy', line_id: 'eeeeeeeeeeee', resolved: true },
        ],
      }),
      makeLine(12, 'cccccccccccc'),
    ].map((line) => [lineLocKey(line.loc), { line, raw: undefined }]),
  );
  const verified = [key(OPEN, 'aaaaaaaaaaaa'), key(OTHER, 'dddddddddddd')];
  const open = { asked: { note: OPEN, vault: VAULT }, vault: VAULT, path: OPEN, title: 'Policy' };
  const byTitle = { ...open, asked: { note: 'Policy as asked', vault: undefined } };
  const here = { vault: VAULT, path: OPEN, confirmed: true };
  const hereBefore = { ...here, confirmed: false };
  const elsewhere = { vault: VAULT, path: OTHER, confirmed: true };
  const lines = (...ids: string[]) => ({ keys: ids.map((id) => key(OPEN, id)), note: false });
  const NOTE = { keys: [], note: true };

  it.each([
    // Known for certain: a read of this session and revision found the address to be the note.
    ['a title that led to the note', { note: 'Any title', vault: VAULT }, open, [here], NOTE],
    ['a title with no vault that led to the note', { note: 'Any title' }, open, [here], NOTE],
    [
      'a span by a title that led to the note',
      { note: 'Any title', vault: VAULT, lines: [9, 9] },
      open,
      [here],
      lines('bbbbbbbbbbbb'),
    ],
    [
      'a line id by a title that led to the note',
      { note: 'Any title', vault: VAULT, line_id: 'cccccccccccc' },
      open,
      [here],
      { keys: [key('Any title', 'cccccccccccc'), key(OPEN, 'cccccccccccc')], note: false },
    ],
    [
      'a title that led to the note and to another',
      { note: 'Any title', vault: VAULT },
      open,
      [elsewhere, here],
      NOTE,
    ],
    // Known for certain to be another note: its lines, and nothing of the open note,
    // whatever else the name is like.
    [
      'the title of the note, which led to another note',
      { note: 'Policy', vault: VAULT },
      open,
      [elsewhere],
      { keys: [key(OTHER, 'dddddddddddd')], note: false },
    ],
    [
      'a line id by a title that led to another note',
      { note: 'Policy v3', vault: VAULT, line_id: 'dddddddddddd' },
      open,
      [elsewhere],
      { keys: [key('Policy v3', 'dddddddddddd'), key(OTHER, 'dddddddddddd')], note: false },
    ],
    // Not known for certain, and something ties the address to the note.
    [
      'a title that led to the note before',
      { note: 'Any title', vault: VAULT },
      open,
      [hereBefore],
      NOTE,
    ],
    [
      'the name asked for, now with the vault',
      { note: 'Policy as asked', vault: VAULT },
      byTitle,
      [],
      NOTE,
    ],
    ['the title of the note, in another case', { note: 'policy', vault: VAULT }, open, [], NOTE],
    ['the title of the note, with no vault', { note: 'Policy' }, open, [], NOTE],
    [
      'a title by which a line points into the note',
      { note: 'Policy as pointed', vault: VAULT },
      open,
      [],
      NOTE,
    ],
    [
      'a span by the title of the note',
      { note: 'Policy', vault: VAULT, lines: [8, 9] },
      open,
      [],
      lines('aaaaaaaaaaaa', 'bbbbbbbbbbbb'),
    ],
    [
      'a line id by the title of the note',
      { note: 'Policy', vault: VAULT, line_id: 'cccccccccccc' },
      open,
      [],
      { keys: [key('Policy', 'cccccccccccc'), key(OPEN, 'cccccccccccc')], note: false },
    ],
    // No tie to the note: another note's.
    [
      'a title by which a line points out of the note',
      { note: 'Older policy', vault: VAULT },
      open,
      [],
      lines(),
    ],
    ['a title nothing ties to the note', { note: 'Policy v3', vault: VAULT }, open, [], lines()],
    ['the title of the note in another vault', { note: 'Policy', vault: 'org' }, open, [], lines()],
    [
      'a title that led to the note before, in another vault',
      { note: 'Any title', vault: 'org' },
      open,
      [hereBefore],
      lines(),
    ],
  ] as const)('a refused read of %s', (_what, target, note, led, expected) => {
    expect(withdrawnBy(target, note, known, verified, led)).toEqual(expected);
  });
});

describe('watchRefusals: every refused read, whoever asked', () => {
  function watched(answer: (tool: string) => unknown) {
    const base = {
      call: (tool: string) => {
        const result = answer(tool);
        // jsdom's DOMException is no Error.
        return result instanceof Error || result instanceof DOMException
          ? Promise.reject(result)
          : Promise.resolve(result);
      },
    } as unknown as ApiClient;
    const watch = watchRefusals(base);
    const asked: WatchedCall[] = [];
    const heard: WatchedCall[] = [];
    const stop = watch.listen((call) => {
      asked.push(call);
      return () => heard.push(call);
    });
    return { api: watch.api, asked, heard, stop };
  }

  it.each([
    [new ApiError(403, 'refused', 'Forbidden'), 1],
    [new ApiError(404, 'not_found', 'Not found'), 1],
    [new ApiError(429, 'refused', 'Slow down'), 0],
    [new ApiError(503, 'internal', 'Busy'), 0],
    [new ApiError(0, 'network', 'Offline'), 0],
    [new DOMException('Aborted', 'AbortError'), 0],
  ])(
    'tells of a read answered with %s %i time(s), and the asker still gets the error',
    async (error, times) => {
      const { api, heard } = watched(() => error);
      const args = { note: 'decisions/policy.md', vault: VAULT, lines: [9, 9] as [number, number] };
      await expect(api.call('read', args)).rejects.toBe(error);
      expect(heard).toEqual(times === 1 ? [{ tool: 'read', args }] : []);
      const linked = { note: 'decisions/policy.md', vault: VAULT, line_id: 'bbbbbbbbbbbb' };
      await expect(api.call('links', linked)).rejects.toBe(error);
      expect(heard.slice(times)).toEqual(times === 1 ? [{ tool: 'links', args: linked }] : []);
    },
  );

  it('tells of nothing for an answer, for another tool, or once nobody listens', async () => {
    const refusal = new ApiError(403, 'refused', 'Forbidden');
    const { api, asked, heard, stop } = watched((tool) =>
      tool === 'read' ? { ok: true } : refusal,
    );
    await expect(api.call('read', { note: 'decisions/policy.md' })).resolves.toEqual({ ok: true });
    await expect(api.call('status', {})).rejects.toBe(refusal);
    // The listener is asked as each read is made, and told only of a refusal.
    expect(asked).toEqual([{ tool: 'read', args: { note: 'decisions/policy.md' } }]);
    expect(heard).toEqual([]);
    stop();
    await expect(api.call('links', { note: 'decisions/policy.md' })).rejects.toBe(refusal);
    expect(asked).toHaveLength(1);
    expect(heard).toEqual([]);
  });
});

describe('watchRefusals: where an address led, for the session and revision that hold', () => {
  const PATH = 'decisions/policy.md';
  const refusal = () => new ApiError(403, 'refused', 'Forbidden');
  const found = (note = PATH, extra: Partial<NoteLoc> = {}): ReadResult => ({
    loc: { vault: VAULT, note, checksum: CHECKSUM, ...extra },
    text: '',
    truncated: false,
    lines: [],
  });

  /** A watched client whose answers are taken from `answers`, in order. */
  function watched(answers: unknown[]) {
    const pending = [...answers];
    const base = {
      call: () => {
        const result = pending.shift();
        if (typeof result === 'function') return (result as () => Promise<unknown>)();
        return result instanceof Error ? Promise.reject(result) : Promise.resolve(result);
      },
    } as unknown as ApiClient;
    const watch = watchRefusals(base);
    const led: unknown[] = [];
    watch.listen(() => (places) => led.push(places));
    return { ...watch, led };
  }

  it('tells a refusal where the same note and vault led, and nothing for another address', async () => {
    const { api, bind, led } = watched([found(), refusal(), refusal(), refusal(), refusal()]);
    bind('revision 1');
    const byTitle = { note: 'Policy', vault: VAULT };
    await api.call('read', { ...byTitle, verbosity: 'detailed' });
    await expect(api.call('read', { ...byTitle, lines: [9, 9] })).rejects.toThrow();
    await expect(api.call('links', { ...byTitle, line_id: 'bbbbbbbbbbbb' })).rejects.toThrow();
    // The same title with no vault, or in another vault, was never read: nothing is known.
    await expect(api.call('read', { note: 'Policy' })).rejects.toThrow();
    await expect(api.call('read', { note: 'Policy', vault: 'org' })).rejects.toThrow();
    const here = [{ vault: VAULT, path: PATH, confirmed: true }];
    expect(led).toEqual([here, here, [], []]);
  });

  it('keeps every place an address led to', async () => {
    const { api, bind, led } = watched([found(), found('decisions/policy-v3.md'), refusal()]);
    bind('revision 1');
    await api.call('read', { note: 'Policy' });
    await api.call('read', { note: 'Policy' });
    await expect(api.call('read', { note: 'Policy' })).rejects.toThrow();
    expect(led).toEqual([
      [
        { vault: VAULT, path: PATH, confirmed: true },
        { vault: VAULT, path: 'decisions/policy-v3.md', confirmed: true },
      ],
    ]);
  });

  it('holds it for certain only under the session and revision it was read in', async () => {
    const { api, bind, led } = watched([found(), refusal(), refusal(), found(), refusal()]);
    bind('revision 1');
    await api.call('read', { note: 'Policy' });
    await expect(api.call('read', { note: 'Policy' })).rejects.toThrow();
    bind('revision 2');
    await expect(api.call('read', { note: 'Policy' })).rejects.toThrow();
    // Read again under the new revision, it is certain again.
    await api.call('read', { note: 'Policy' });
    await expect(api.call('read', { note: 'Policy' })).rejects.toThrow();
    expect(led).toEqual([
      [{ vault: VAULT, path: PATH, confirmed: true }],
      [{ vault: VAULT, path: PATH, confirmed: false }],
      [{ vault: VAULT, path: PATH, confirmed: true }],
    ]);
  });

  it('is not certain of a refusal asked under an earlier revision', async () => {
    let refuse: (error: ApiError) => void = () => undefined;
    const late = () =>
      new Promise((_resolve, reject) => {
        refuse = reject;
      });
    const { api, bind, led } = watched([found(), late]);
    bind('revision 1');
    await api.call('read', { note: 'Policy' });
    const asked = api.call('read', { note: 'Policy' });
    bind('revision 2');
    refuse(refusal());
    await expect(asked).rejects.toThrow();
    expect(led).toEqual([[{ vault: VAULT, path: PATH, confirmed: false }]]);
  });

  it('learns nothing from an answer asked under an earlier revision, a cut place, or links', async () => {
    let answer: (result: ReadResult) => void = () => undefined;
    const late = () =>
      new Promise((resolve) => {
        answer = resolve;
      });
    const { api, bind, led } = watched([
      late,
      refusal(),
      found(PATH, { cut: true }),
      refusal(),
      { more: false, edges: [] },
      refusal(),
    ]);
    bind('revision 1');
    const asked = api.call('read', { note: 'Policy' });
    bind('revision 2');
    answer(found());
    await asked;
    await expect(api.call('read', { note: 'Policy' })).rejects.toThrow();
    await api.call('read', { note: 'Cut' });
    await expect(api.call('read', { note: 'Cut' })).rejects.toThrow();
    await api.call('links', { note: 'Linked', line_id: 'bbbbbbbbbbbb' });
    await expect(api.call('read', { note: 'Linked' })).rejects.toThrow();
    expect(led).toEqual([[], [], []]);
  });
});
