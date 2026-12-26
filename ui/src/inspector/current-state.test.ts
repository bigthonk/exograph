import { describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { ObsLine } from '../api/generated';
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

    // After both replacements: C is the single applicable successor (2 hops).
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

    // Between replacement 1 and 2: B is the applicable successor (1 hop), with C upcoming!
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

    // Before replacement 1: A is current on 2026-11-10, with B upcoming!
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

  it('marks an explicitly ended decision with no active replacement as withdrawn', () => {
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
    expect(afterEnd.endedOn).toBe('2026-11-01');
    expect(afterEnd.successors).toEqual([]);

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

  it('marks an active contradiction as disputed and respects its effective date and resolution', () => {
    const locD = noteLoc(15, 'dddddddddddd', VAULT, 'decisions/review.md');
    const locFix = noteLoc(16, 'eeeeeeeeeeee', VAULT, 'decisions/review.md');
    const lineA = makeLine(8, 'aaaaaaaaaaaa', { valid: { from: '2026-11-01' } });
    const lineD = makeLine(
      15,
      'dddddddddddd',
      {
        category: 'contradiction',
        valid: { from: '2026-11-10', to: '2026-11-20' },
        superseded_by: [locFix],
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
      loaded(lineD, '- [contradiction] Legal rejected 30 days #stated (2026-11-10)'),
      loaded(lineFix, '- [supersedes] Legal cleared 30 days #stated (2026-11-20)'),
    ]);

    // Before contradiction starts: current, with upcoming contradiction.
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

    // While contradiction is active: disputed!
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
    expect(during.conflicts[0]?.body).toBe('Legal rejected 30 days');

    // After the contradiction itself was superseded: current again!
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
  });

  it('withholds hidden successors on revoked access without leaking their details', () => {
    const secretLoc = noteLoc(9, '999999999999', 'team/restricted', 'secret-plan.md');
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-11-01', to: '2026-11-20' },
      superseded_by: [secretLoc],
    });
    // Even if `nodes` somehow held the line, readableVaults enforces the boundary!
    const secretLine = makeLine(
      9,
      '999999999999',
      { category: 'supersedes', valid: { from: '2026-11-20' } },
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
      nodes: new Map([loaded(secretLine, '- [supersedes] Secret policy #stated (2026-11-20)')]),
    });
    expect(result.state).toBe('replaced');
    expect(result.successors).toEqual([]);
    expect(result.withheldSuccessors).toBe(1);
    expect(result.ambiguous).toBe(true);
    expect(JSON.stringify(result)).not.toContain('secret-plan');
    expect(JSON.stringify(result)).not.toContain('Secret policy');
    expect(JSON.stringify(result)).not.toContain('team/restricted');
    expect(JSON.stringify(result)).not.toContain('999999999999');
  });

  it('does not expose an intermediate successor as current when its own replacement is hidden', () => {
    const locB = noteLoc(10, 'bbbbbbbbbbbb', VAULT, 'decisions/policy.md');
    const locHidden = noteLoc(11, 'cccccccccccc', VAULT, 'private.md');
    const lineA = makeLine(8, 'aaaaaaaaaaaa', {
      valid: { from: '2026-11-01', to: '2026-11-10' },
      superseded_by: [locB],
    });
    const lineB = makeLine(10, 'bbbbbbbbbbbb', {
      category: 'supersedes',
      valid: { from: '2026-11-10', to: '2026-11-20' },
      superseded_by: [locHidden],
    });
    const result = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Policy v1 #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map<string, ResolvedNode>([
        loaded(lineB, '- [supersedes] Policy v2 #stated (2026-11-10)'),
        [lineLocKey(locHidden), { status: 'hidden' }],
      ]),
    });
    expect(result.state).toBe('replaced');
    expect(result.successors).toEqual([]);
    expect(result.withheldSuccessors).toBe(1);
    expect(result.ambiguous).toBe(true);
  });

  it('distinguishes missing/incomplete data from a negative result (unverifiable)', () => {
    const line = makeLine(8, 'aaaaaaaaaaaa');
    const raw = '- [decision] Keep cache TTL at 5m #stated (2026-11-01)';

    // Failed incoming links query -> unverifiable & retryable, NEVER current.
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

    // Server-cut record -> unverifiable, NEVER current.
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

    // Undated line -> unverifiable, NEVER current.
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

    // Paged incoming links truncated -> unverifiable, NEVER current.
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

    // Revoked access to the selected line's own vault -> unverifiable, NEVER current.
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

  it('handles replacement cycles safely without infinite recursion or picking a winner', () => {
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
    const result = evaluateCurrentState({
      line: lineA,
      raw: '- [decision] Option A #stated (2026-11-01)',
      day: '2026-12-01',
      asOf: undefined,
      readableVaults: [VAULT],
      incoming: CLEAN_INCOMING,
      nodes: new Map([loaded(lineB, '- [supersedes] Option B #stated (2026-11-05)')]),
    });
    expect(result.state).toBe('replaced');
    expect(result.cycleDetected).toBe(true);
    expect(result.ambiguous).toBe(true);
  });
});
