import { describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { NoteLoc, ObsLine } from '../api/generated';
import { ADA, VAULT, noteLoc, obsLine } from '../provenance/testing';
import {
  evaluateCurrentState,
  lineLocKey,
  type IncomingLinkSummary,
  type ResolvedNode,
} from './current-state';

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
        ['Policy\naaaaaaaaaaaa', loaded(lineA, '- [decision] 30 days #stated (2026-11-01)')[1]],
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
    expect(JSON.stringify(result)).not.toContain('secret-plan');
    expect(JSON.stringify(result)).not.toContain('Secret policy');
    expect(JSON.stringify(result)).not.toContain('team/restricted');
    expect(JSON.stringify(result)).not.toContain('999999999999');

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
    expect(JSON.stringify(deniedAfterRead)).not.toContain('Revoked mid-flight');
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
    // Intermediate B's links failed with 503 + Retry-After: C must NOT be unambiguous.
    const failedMid = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy v1 #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([
        loaded(lineB, '- [supersedes] Policy v2 #stated (2026-11-10)', {
          complete: false,
          error: new ApiError(503, 'internal', 'Busy', undefined, undefined, 15),
          supersedes: [],
          contradicts: [],
        }),
        loaded(lineC, '- [supersedes] Policy v3 #stated (2026-11-20)'),
      ]),
    });
    expect(failedMid.state).toBe('replaced');
    expect(failedMid.ambiguous).toBe(true);
    expect(failedMid.retryable).toBe(true);
    expect(failedMid.retryError?.retryAfter).toBe(15);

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

    // Converging 40-node DAG (node i -> node i+1, node i+2): O(V + E), must stay fast.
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
    expect(revokedRoot.successors).toEqual([]);
  });
});
