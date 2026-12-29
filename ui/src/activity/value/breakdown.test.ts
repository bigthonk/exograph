import { describe, expect, it } from 'vitest';

import type { Link, ObsLine } from '../../api/generated';
import {
  BERTH,
  DISPUTE,
  ENDORSED,
  FEE,
  HARBOR,
  HIDDEN,
  NEW_FEE,
  PLAN,
  S1,
  S2,
  S3,
  TIDE,
  UNTIL,
  VAULT,
  at,
  byPerson,
  emptyInput,
  inputOf,
  link,
  loc,
  written,
} from './fixture';
import { measureValue } from './measure';
import type { DownstreamBreakdown, Value, ValueInput } from './types';

function reusedOf(input: ValueInput): Value {
  const value = measureValue(input).values.find((v) => v.id === 'reused');
  if (!value) throw new Error('missing reused value');
  return value;
}

function breakdownOf(input: ValueInput): DownstreamBreakdown {
  const value = reusedOf(input);
  if (value.state === 'unavailable' || value.state === 'estimate' || !value.breakdown) {
    throw new Error(`expected breakdown, got ${value.state}`);
  }
  return value.breakdown;
}

describe('downstream decision breakdown', () => {
  it('separates decisions from non-decision lines in the harbour fixture', () => {
    const breakdown = breakdownOf(HARBOR);
    expect(breakdown.citations).toBe(4);
    expect(breakdown.decisions).toHaveLength(1);
    expect(breakdown.decisionCitations).toBe(1);
    expect(breakdown.decisions[0]).toMatchObject({
      place: PLAN,
      category: 'decision',
      citations: [{ relation: 'mentions', target: BERTH }],
    });
    expect(breakdown.nonDecisions.map((g) => [g.place.line_id, g.category])).toEqual([
      [ENDORSED.line_id, 'endorsed'],
      [DISPUTE.line_id, 'contradiction'],
      [NEW_FEE.line_id, 'supersedes'],
    ]);
    expect(breakdown.nonDecisionCitations).toBe(3);
    expect(breakdown.unclassified).toEqual([]);
    expect(breakdown.unclassifiedCitations).toBe(0);
    expect(breakdown.unresolved).toEqual([]);
  });

  it('keeps repeated links within one decision as 1 distinct decision with all underlying citations', () => {
    const berthTwo = at(BERTH.note, '111111111112');
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        written(berthTwo, `${S1}.2`, '2026-02-20T10:05:00Z', { category: 'rule' }),
        written(TIDE, `${S1}.3`, '2026-02-20T10:10:00Z', { category: 'fact' }),
        written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('evidence', PLAN, { vault: VAULT, note: TIDE.note }),
        link('relation', PLAN, BERTH, 'mentions'),
        link('relation', PLAN, BERTH, 'depends_on'),
        link('relation', PLAN, berthTwo, 'mentions'),
        link('relation', PLAN, { vault: VAULT, note: BERTH.note }, 'mentions'),
        link('relation', PLAN, TIDE, 'mentions'),
        // Exact duplicate record must not inflate counts.
        link('relation', PLAN, BERTH, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('complete');
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(5);
    expect(breakdown.decisions).toHaveLength(1);
    expect(breakdown.decisionCitations).toBe(5);
    expect(breakdown.nonDecisions).toHaveLength(0);
    expect(breakdown.unclassified).toHaveLength(0);
    expect(breakdown.unresolved).toHaveLength(0);
    expect(
      breakdown.decisions[0]?.citations.map((c) => [c.relation, c.target.note, c.target.line_id]),
    ).toEqual([
      ['mentions', BERTH.note, BERTH.line_id],
      ['depends_on', BERTH.note, BERTH.line_id],
      ['mentions', berthTwo.note, berthTwo.line_id],
      ['mentions', BERTH.note, undefined],
      ['mentions', TIDE.note, TIDE.line_id],
    ]);
  });

  it('keys distinct decisions by visible observation identity even when wording matches', () => {
    const sameNoteSecond = at(PLAN.note, '444444444445');
    const otherNote = at('plans/dock.md', '444444444444');
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' }),
        written(sameNoteSecond, `${S2}.2`, '2026-03-05T09:10:00Z', { category: 'decision' }),
        written(otherNote, `${S3}.1`, '2026-03-06T09:10:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, BERTH, 'mentions'),
        link('evidence', sameNoteSecond, { vault: VAULT, note: BERTH.note }),
        link('relation', sameNoteSecond, BERTH, 'mentions'),
        link('evidence', otherNote, { vault: VAULT, note: BERTH.note }),
        link('relation', otherNote, BERTH, 'mentions'),
      ],
    });
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(3);
    expect(breakdown.decisions).toHaveLength(3);
    expect(breakdown.decisions.map((d) => d.place)).toEqual([PLAN, sameNoteSecond, otherNote]);
  });

  it('requires exact category decision and puts padded variants under non-decision lines', () => {
    const padded = at('plans/padded.md', '444444444446');
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        written(padded, `${S2}.1`, '2026-03-04T09:10:00Z', { category: ' decision ' }),
      ],
      links: [
        link('evidence', padded, { vault: VAULT, note: BERTH.note }),
        link('relation', padded, BERTH, 'mentions'),
      ],
    });
    const breakdown = breakdownOf(input);
    expect(breakdown.decisions).toHaveLength(0);
    expect(breakdown.nonDecisions).toHaveLength(1);
    expect(breakdown.nonDecisions[0]?.category).toBe(' decision ');
  });

  it('marks replaced lines only when a replacement is in a readable vault', () => {
    const correction = at(PLAN.note, '888888888888');
    const hiddenReplacement = at('secret.md', '999999999999', HIDDEN);
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', {
          category: 'rule',
          superseded_by: [loc(hiddenReplacement)],
        }),
        written(FEE, `${S1}.2`, '2026-02-20T10:05:00Z', {
          category: 'fact',
          superseded_by: [loc(NEW_FEE)],
        }),
        written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', {
          category: 'decision',
          superseded_by: [loc(correction)],
        }),
        written(correction, `${S2}.2`, '2026-03-04T10:00:00Z', { category: 'supersedes' }),
        written(NEW_FEE, `${S2}.3`, '2026-03-05T09:00:00Z', { category: 'supersedes' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('evidence', PLAN, { vault: VAULT, note: FEE.note }),
        link('relation', PLAN, BERTH, 'mentions'),
        link('relation', PLAN, FEE, 'mentions'),
        link('evidence', correction, { vault: VAULT, note: BERTH.note }),
        link('relation', correction, BERTH, 'mentions'),
      ],
    });
    const breakdown = breakdownOf(input);
    expect(breakdown.decisions).toHaveLength(1);
    expect(breakdown.decisions[0]?.replaced).toBe(true);
    expect(breakdown.decisions[0]?.citations[0]?.replaced).toBeUndefined();
    expect(breakdown.decisions[0]?.citations[1]?.replaced).toBe(true);
    expect(breakdown.nonDecisions).toHaveLength(1);
    expect(breakdown.nonDecisions[0]).toMatchObject({
      place: correction,
      category: 'supersedes',
    });
  });

  it('separates confirmed unclassified destinations from unresolved candidates and stays consistent with reused counts', () => {
    const noCat = at('plans/no-cat.md', 'a11111111111');
    const cutConfirmed = at('plans/cut-ok.md', 'a22222222222');
    const missingWithWrite = at('plans/unread-with-write.md', 'a33333333333');
    const missingNoWrite = at('plans/unread-no-write.md', 'a44444444444');
    const noteOnly = { vault: VAULT, note: 'plans/note-only.md' };

    const cutConfirmedWritten = written(cutConfirmed, `${S2}.2`, '2026-03-04T09:30:00Z', {
      category: 'decision',
    });
    const cutConfirmedObs: ObsLine = { ...cutConfirmedWritten.obs, cut: true };
    const missingWrite = written(missingWithWrite, `${S2}.3`, '2026-03-04T10:00:00Z', {
      category: 'decision',
    });

    const base = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        written(noCat, `${S2}.1`, '2026-03-04T09:00:00Z', { category: '   ' }),
        cutConfirmedObs,
      ],
      links: [
        link('evidence', noCat, { vault: VAULT, note: BERTH.note }),
        link('relation', noCat, BERTH, 'mentions'),
        link('evidence', cutConfirmed, { vault: VAULT, note: BERTH.note }),
        link('relation', cutConfirmed, BERTH, 'mentions'),
        link('evidence', missingWithWrite, { vault: VAULT, note: BERTH.note }),
        link('relation', missingWithWrite, BERTH, 'mentions'),
        link('evidence', missingNoWrite, { vault: VAULT, note: BERTH.note }),
        link('relation', missingNoWrite, BERTH, 'mentions'),
        link('relation', noteOnly, BERTH, 'mentions'),
      ],
    });
    const input: ValueInput = {
      ...base,
      writes:
        base.writes.state === 'read'
          ? {
              ...base.writes,
              records: [...base.writes.records, cutConfirmedWritten.write, missingWrite.write],
            }
          : base.writes,
    };

    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    expect(value.state === 'partial' && value.count).toBe(1);
    expect(value.reasons.map((r) => r.kind)).toContain('unclassified');

    const breakdown = breakdownOf(input);
    expect(breakdown.decisions).toHaveLength(0);
    expect(breakdown.nonDecisions).toHaveLength(0);
    expect(breakdown.unclassified.map((g) => [g.place.note, g.unclassifiedReason])).toEqual([
      ['plans/no-cat.md', 'missing-category'],
      ['plans/cut-ok.md', 'cut-destination'],
    ]);
    expect(breakdown.unclassifiedCitations).toBe(2);
    expect(breakdown.citations).toBe(2);

    // Missing destinations never produce confirmed citations when `reused` has no observed destination.
    expect(breakdown.unresolved.map((g) => [g.place.note, g.unresolvedReasons])).toEqual([
      ['plans/unread-with-write.md', ['missing-line']],
      ['plans/unread-no-write.md', ['missing-line']],
      ['plans/note-only.md', ['missing-identity']],
    ]);
  });

  it('never confirms a missing-only destination while reused reports zero source notes', () => {
    const missingDest = at('plans/missing-only.md', 'a55555555555');
    const missingWrite = written(missingDest, `${S2}.1`, '2026-03-04T10:00:00Z', {
      category: 'decision',
    });
    const base = inputOf({
      lines: [written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' })],
      links: [
        link('evidence', missingDest, { vault: VAULT, note: BERTH.note }),
        link('relation', missingDest, BERTH, 'mentions'),
      ],
    });
    const input: ValueInput = {
      ...base,
      writes:
        base.writes.state === 'read'
          ? { ...base.writes, records: [...base.writes.records, missingWrite.write] }
          : base.writes,
    };
    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.unclassified).toHaveLength(0);
    expect(breakdown.unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [missingDest, ['missing-line']],
    ]);
  });

  it('never combines metadata from different writes on a cut destination', () => {
    const berth = written(BERTH, `${S1}.1`, '2026-02-10T10:00:00Z', { category: 'rule' });
    const oldPlan = written(PLAN, `${S2}.1`, '2026-02-20T10:00:00Z', { category: 'decision' });
    const marchSameSession = written(PLAN, `${S1}.2`, '2026-03-04T10:00:00Z', {
      category: 'decision',
    });
    const base = inputOf({
      lines: [berth, { ...oldPlan.obs, cut: true }, marchSameSession],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, BERTH, 'mentions'),
      ],
    });
    const value = reusedOf(base);
    expect(value.state).toBe('complete');
    const breakdown = breakdownOf(base);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.decisions).toEqual([]);
    expect(breakdown.unclassified).toEqual([]);
    expect(breakdown.unresolved).toEqual([]);
  });

  it('enforces whole-note ownership even when a repeated source observation shares a line_id', () => {
    const s1Rule = written(BERTH, `${S1}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    const s2RepeatedRule = written(BERTH, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'rule' });
    const s2Decision = written(PLAN, `${S2}.2`, '2026-03-04T10:00:00Z', { category: 'decision' });
    const input = inputOf({
      lines: [s1Rule, s2RepeatedRule, s2Decision],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, { vault: VAULT, note: BERTH.note }, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('complete');
    expect(value.state === 'complete' && [value.count, value.of]).toEqual([0, 1]);
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.decisions).toEqual([]);
    expect(breakdown.unresolved).toEqual([]);
  });

  it('keeps unserved note-only links and uncertain cut-destination timing out of confirmed citations', () => {
    const cutSameSecond = at('plans/cut-same-sec.md', 'b11111111111');
    const noteOnly = { vault: VAULT, note: 'plans/note-only.md' };
    const sourceWritten = written(BERTH, `${S1}.1`, '2026-03-04T09:00:00Z', { category: 'rule' });
    const cutWritten = written(cutSameSecond, `${S2}.1`, '2026-03-04T09:00:00Z', {
      category: 'decision',
    });
    const base = inputOf({
      lines: [sourceWritten, { ...cutWritten.obs, cut: true }],
      links: [
        link('relation', noteOnly, BERTH, 'mentions'),
        link('evidence', cutSameSecond, { vault: VAULT, note: BERTH.note }),
        link('relation', cutSameSecond, BERTH, 'mentions'),
      ],
    });
    const input: ValueInput = {
      ...base,
      writes:
        base.writes.state === 'read'
          ? { ...base.writes, records: [...base.writes.records, cutWritten.write] }
          : base.writes,
    };
    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.unclassified).toHaveLength(0);
    expect(breakdown.unresolved.map((g) => [g.place.note, g.unresolvedReasons])).toEqual([
      ['plans/cut-same-sec.md', ['time-unknown']],
      ['plans/note-only.md', ['missing-identity']],
    ]);
  });

  it('treats missing write_id on a served in-window decision or AI source as unresolved rather than a complete negative', () => {
    const noSessionDest = written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', {
      category: 'decision',
    }).obs;
    delete noSessionDest.write_id;
    const inputDest = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        noSessionDest,
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, BERTH, 'mentions'),
      ],
    });
    const destValue = reusedOf(inputDest);
    expect(destValue.state).toBe('partial');
    expect(breakdownOf(inputDest).citations).toBe(0);
    expect(breakdownOf(inputDest).unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [PLAN, ['session-unknown']],
    ]);

    const noSessionSource = written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', {
      category: 'rule',
    }).obs;
    delete noSessionSource.write_id;
    const inputSource = inputOf({
      lines: [
        noSessionSource,
        written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, BERTH, 'mentions'),
      ],
    });
    const sourceValue = reusedOf(inputSource);
    expect(sourceValue.state).toBe('partial');
    expect(breakdownOf(inputSource).citations).toBe(0);
    expect(breakdownOf(inputSource).unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [PLAN, ['session-unknown']],
    ]);
  });

  it('marks reused partial when a second decision has uncertain ordering even if the same source was already confirmed', () => {
    const decisionA = at('plans/a.md', 'd11111111111');
    const decisionB = at('plans/b.md', 'd22222222222');
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-03-04T09:00:00Z', { category: 'rule' }),
        written(decisionA, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' }),
        written(decisionB, `${S3}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', decisionA, { vault: VAULT, note: BERTH.note }),
        link('relation', decisionA, BERTH, 'mentions'),
        link('evidence', decisionB, { vault: VAULT, note: BERTH.note }),
        link('relation', decisionB, BERTH, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    expect(value.reasons.filter((r) => r.kind === 'undecided')).toHaveLength(1);
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(1);
    expect(breakdown.decisions.map((d) => d.place)).toEqual([decisionA]);
    expect(breakdown.unresolved.map((u) => [u.place, u.unresolvedReasons])).toEqual([
      [decisionB, ['time-unknown']],
    ]);
  });

  it('groups multiple unresolved reasons for one observation into a single destination entry and deduplicates undecided reasons', () => {
    const missingSource = at(TIDE.note, '999999999999');
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-03-04T09:00:00Z', { category: 'rule' }),
        written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('evidence', PLAN, { vault: VAULT, note: TIDE.note }),
        link('relation', PLAN, BERTH, 'mentions'),
        link('relation', PLAN, missingSource, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    expect(value.reasons.filter((r) => r.kind === 'undecided')).toHaveLength(1);
    const breakdown = breakdownOf(input);
    expect(breakdown.unresolved).toHaveLength(1);
    expect(breakdown.unresolved[0]?.place).toEqual(PLAN);
    expect(breakdown.unresolved[0]?.unresolvedReasons).toEqual(['time-unknown', 'line-missing']);
    expect(breakdown.unresolved[0]?.citations.map((c) => c.unresolvedReason)).toEqual([
      'time-unknown',
      'line-missing',
    ]);
  });

  it('keeps a cut-only whole-note source in undecided rather than recording a not-named miss', () => {
    const cutSource: ObsLine = {
      ...written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }).obs,
      cut: true,
    };
    const input = inputOf({
      lines: [
        cutSource,
        written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, { vault: VAULT, note: BERTH.note }, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    expect(value.state === 'partial' && value.missed).toEqual([]);
    expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
      'line-missing',
    ]);
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [PLAN, ['line-missing']],
    ]);
  });

  it('enforces whole-note ownership and same-session write sequence on missing destinations', () => {
    const s1Rule = at('rules/shared.md', 'e11111111111');
    const s2EarlierRule = at('rules/shared.md', 'e22222222222');
    const s2LaterRule = at('rules/later-shared.md', 'e22222222223');
    const missingExcluded = at('plans/missing-own.md', 'e33333333333');
    const missingLaterSameSec = at('plans/missing-seq.md', 'e44444444444');
    const excludedWrite = written(missingExcluded, `${S2}.2`, '2026-03-04T10:00:00Z', {
      category: 'decision',
    });
    const seqWrite = written(missingLaterSameSec, `${S2}.2`, '2026-03-04T10:00:00Z', {
      category: 'decision',
    });

    // Case 1: S2 wrote to shared.md before S2.2 -> excluded completely.
    const baseExcluded = inputOf({
      lines: [
        written(s1Rule, `${S1}.1`, '2026-03-04T08:00:00Z', { category: 'rule' }),
        written(s2EarlierRule, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'rule' }),
      ],
      links: [
        link('evidence', missingExcluded, { vault: VAULT, note: s1Rule.note }),
        link('relation', missingExcluded, { vault: VAULT, note: s1Rule.note }, 'mentions'),
      ],
    });
    const inputExcluded: ValueInput = {
      ...baseExcluded,
      writes:
        baseExcluded.writes.state === 'read'
          ? {
              ...baseExcluded.writes,
              records: [...baseExcluded.writes.records, excludedWrite.write],
            }
          : baseExcluded.writes,
    };
    expect(breakdownOf(inputExcluded).citations).toBe(0);
    expect(breakdownOf(inputExcluded).unresolved).toEqual([]);
    // The line was not read, so nothing says whether it was served the note it does not
    // cite: the note is neither a miss nor out of the denominator.
    const excluded = reusedOf(inputExcluded);
    expect(excluded.state).toBe('partial');
    expect(excluded.state === 'partial' && [excluded.count, excluded.of]).toEqual([0, 0]);
    expect(excluded.state === 'partial' && excluded.undecided.map((i) => i.miss)).toEqual([
      'line-missing',
    ]);

    // Case 2: S1 wrote yesterday, S2 wrote missing S2.2 and then S2.3 in the same second ->
    // S2.3 is after S2.2 by write sequence, so the reason is `missing-line` (not `time-unknown`).
    const s1Yesterday = at(s2LaterRule.note, 'e11111111112');
    const baseSeq = inputOf({
      lines: [
        written(s1Yesterday, `${S1}.1`, '2026-03-03T10:00:00Z', { category: 'rule' }),
        written(s2LaterRule, `${S2}.3`, '2026-03-04T10:00:00Z', { category: 'rule' }),
      ],
      links: [
        link('evidence', missingLaterSameSec, { vault: VAULT, note: s2LaterRule.note }),
        link('relation', missingLaterSameSec, { vault: VAULT, note: s2LaterRule.note }, 'mentions'),
      ],
    });
    const inputSeq: ValueInput = {
      ...baseSeq,
      writes:
        baseSeq.writes.state === 'read'
          ? { ...baseSeq.writes, records: [...baseSeq.writes.records, seqWrite.write] }
          : baseSeq.writes,
    };
    expect(breakdownOf(inputSeq).citations).toBe(0);
    expect(breakdownOf(inputSeq).unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [missingLaterSameSec, ['missing-line']],
    ]);
  });

  it('ignores same-session, future, unserved, and unreadable-vault citations', () => {
    const own = at('plans/own.md', 'c11111111111');
    const laterSource = at('rules/later.md', 'c22222222222');
    const unservedSource = at('rules/unserved.md', 'c33333333333');
    const hiddenSource = at('secret.md', 'c44444444444', HIDDEN);
    const hiddenDecision = at('secret-plan.md', 'c55555555555', HIDDEN);

    const links: Link[] = [
      link('evidence', PLAN, { vault: VAULT, note: own.note }),
      link('relation', PLAN, own, 'mentions'),
      link('evidence', PLAN, { vault: VAULT, note: laterSource.note }),
      link('relation', PLAN, laterSource, 'mentions'),
      link('relation', PLAN, unservedSource, 'mentions'),
      link('evidence', PLAN, { vault: HIDDEN, note: hiddenSource.note }),
      link('relation', PLAN, hiddenSource, 'mentions'),
      link('evidence', hiddenDecision, { vault: VAULT, note: BERTH.note }),
      link('relation', hiddenDecision, BERTH, 'mentions'),
    ];
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        written(own, `${S2}.1`, '2026-03-04T08:00:00Z', { category: 'fact' }),
        written(PLAN, `${S2}.2`, '2026-03-04T09:00:00Z', { category: 'decision' }),
        written(laterSource, `${S1}.2`, '2026-03-05T09:00:00Z', { category: 'rule' }),
        written(unservedSource, `${S1}.3`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        written(hiddenSource, `${S1}.4`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        written(hiddenDecision, `${S3}.1`, '2026-03-04T10:00:00Z', { category: 'decision' }),
      ],
      links,
    });
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.decisions).toHaveLength(0);
    expect(breakdown.nonDecisions).toHaveLength(0);
    expect(breakdown.unclassified).toHaveLength(0);
    expect(breakdown.unresolved).toHaveLength(0);
  });

  it('distinguishes missing data from a complete negative result and an incomplete empty reading', () => {
    const unavailable = reusedOf({ ...emptyInput(), links: { state: 'unread', why: 'failed' } });
    expect(unavailable.state).toBe('unavailable');

    const negative = reusedOf(emptyInput());
    expect(negative.state).toBe('complete');
    expect(breakdownOf(emptyInput()).citations).toBe(0);

    const base = emptyInput();
    const partial = reusedOf({
      ...base,
      writes: {
        state: 'read',
        records: [],
        since: base.window.since,
        until: UNTIL,
        gaps: ['more'],
      },
    });
    expect(partial.state).toBe('partial');
    expect(partial.state === 'partial' && partial.breakdown?.citations).toBe(0);
  });

  it('preserves whole-note ownership uncertainty when a target note has an earlier unidentified AI line', () => {
    const mystery = written(at(BERTH.note, '111111111199'), `${S1}.9`, '2026-02-20T10:05:00Z', {
      category: 'fact',
    }).obs;
    delete mystery.write_id;
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        mystery,
        written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, { vault: VAULT, note: BERTH.note }, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    expect(value.state === 'partial' && value.count).toBe(0);
    expect(value.state === 'partial' && value.missed).toEqual([]);
    expect(value.state === 'partial' && value.undecided).toHaveLength(1);
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.decisions).toEqual([]);
    expect(breakdown.unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [PLAN, ['session-unknown']],
    ]);
  });

  it('enforces whole-note ownership for earlier observations that lack loc.line_id', () => {
    const s2NoLineId: ObsLine = {
      ...written(at(BERTH.note, '111111111188'), `${S2}.1`, '2026-02-20T10:05:00Z', {
        category: 'fact',
      }).obs,
      loc: { vault: VAULT, note: BERTH.note, checksum: loc(BERTH).checksum },
    };
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        s2NoLineId,
        written(PLAN, `${S2}.2`, '2026-03-04T09:10:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, { vault: VAULT, note: BERTH.note }, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('complete');
    expect(value.state === 'complete' && value.count).toBe(0);
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.decisions).toEqual([]);
    expect(breakdown.unresolved).toEqual([]);
  });

  it('keeps an explicit citation to an unidentified AI line undecided in reused rather than a not-named miss', () => {
    const mysteryPlace = at(BERTH.note, '111111111177');
    const mystery = written(mysteryPlace, `${S1}.9`, '2026-02-20T10:05:00Z', {
      category: 'fact',
    }).obs;
    delete mystery.write_id;
    const input = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        mystery,
        written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, mysteryPlace, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    expect(value.state === 'partial' && value.missed).toEqual([]);
    expect(value.state === 'partial' && value.of).toBe(0);
    expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
      'session-unknown',
    ]);
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [PLAN, ['session-unknown']],
    ]);
  });

  it('is permutation-invariant when tied source observations disagree on ownership', () => {
    const s1 = written(BERTH, `${S1}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    const s2 = written(BERTH, `${S2}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    const dest = written(PLAN, `${S2}.2`, '2026-03-04T10:00:00Z', { category: 'decision' });
    const make = (pair: readonly [typeof s1, typeof s2]) =>
      inputOf({
        lines: [...pair, dest],
        links: [
          link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
          link('relation', PLAN, BERTH, 'mentions'),
        ],
      });
    const a = reusedOf(make([s1, s2]));
    const b = reusedOf(make([s2, s1]));
    expect(a).toEqual(b);
    expect(a.state).toBe('partial');
    expect(a.state === 'partial' && a.breakdown?.citations).toBe(0);
    expect(a.state === 'partial' && a.breakdown?.unresolved[0]?.unresolvedReasons).toEqual([
      'time-unknown',
    ]);
  });

  it('applies definitive same-session and future exclusions before treating a cut source as unresolved', () => {
    const sameSessionCut = written(
      at('rules/own.md', 'f11111111111'),
      `${S2}.1`,
      '2026-03-04T08:00:00Z',
      { category: 'rule' },
    );
    const futureCut = written(
      at('rules/future.md', 'f22222222222'),
      `${S1}.1`,
      '2026-03-04T10:00:00Z',
      { category: 'rule' },
    );
    const dest = written(PLAN, `${S2}.2`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const base = inputOf({
      lines: [{ ...sameSessionCut.obs, cut: true }, { ...futureCut.obs, cut: true }, dest],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: 'rules/own.md' }),
        link('relation', PLAN, at('rules/own.md', 'f11111111111'), 'mentions'),
        link('evidence', PLAN, { vault: VAULT, note: 'rules/future.md' }),
        link('relation', PLAN, at('rules/future.md', 'f22222222222'), 'mentions'),
      ],
    });
    const input: ValueInput = {
      ...base,
      writes:
        base.writes.state === 'read'
          ? {
              ...base.writes,
              records: [...base.writes.records, sameSessionCut.write, futureCut.write],
            }
          : base.writes,
    };
    const value = reusedOf(input);
    expect(value.state).toBe('complete');
    expect(value.state === 'complete' && [value.count, value.of]).toEqual([0, 0]);
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.unresolved).toEqual([]);
  });

  it('is permutation-invariant when tied destination writes disagree on eligibility', () => {
    const source = written(BERTH, `${S2}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    const destS1 = foundAt(
      written(PLAN, `${S1}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      12,
    );
    const destS2 = foundAt(
      written(PLAN, `${S2}.2`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      13,
    );
    const make = (pair: readonly [typeof destS1, typeof destS2]) =>
      inputOf({
        lines: [source, ...pair],
        links: [12, 13].flatMap((row) => [
          linkFrom(row, 'evidence', PLAN, { vault: VAULT, note: BERTH.note }),
          linkFrom(row, 'relation', PLAN, BERTH, 'mentions'),
        ]),
      });
    const a = reusedOf(make([destS1, destS2]));
    const b = reusedOf(make([destS2, destS1]));
    expect(a).toEqual(b);
    expect(a.state).toBe('partial');
    expect(a.state === 'partial' && a.breakdown?.citations).toBe(0);
    expect(a.state === 'partial' && a.breakdown?.decisions).toEqual([]);
    expect(a.state === 'partial' && a.breakdown?.unresolved[0]?.unresolvedReasons).toEqual([
      'time-unknown',
    ]);
  });

  it('treats overlapping source time intervals as ambiguous first-writer ownership', () => {
    const exactS1 = written(BERTH, `${S1}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    // S2's write timestamp is missing from Activity, leaving only the whole-day stamp span.
    const dayOnlyS2: ObsLine = {
      ...written(BERTH, `${S2}.1`, '2026-03-04T07:00:00Z', { category: 'rule' }).obs,
    };
    const destS2 = written(PLAN, `${S2}.2`, '2026-03-04T10:00:00Z', { category: 'decision' });
    const input = inputOf({
      lines: [exactS1, dayOnlyS2, destS2],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, BERTH, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    expect(value.state === 'partial' && value.count).toBe(0);
    const breakdown = breakdownOf(input);
    expect(breakdown.citations).toBe(0);
    expect(breakdown.decisions).toEqual([]);
    expect(breakdown.unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [PLAN, ['time-unknown']],
    ]);
  });

  it('recognizes whole-note sources lacking loc.line_id and keeps cut ones unresolved', () => {
    const noLineIdObs: ObsLine = {
      ...written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }).obs,
      loc: { vault: VAULT, note: BERTH.note, checksum: loc(BERTH).checksum },
    };
    const dest = written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' });
    const links = [
      link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
      link('relation', PLAN, { vault: VAULT, note: BERTH.note }, 'mentions'),
    ];
    const confirmedInput = inputOf({ lines: [noLineIdObs, dest], links });
    const confirmedVal = reusedOf(confirmedInput);
    expect(confirmedVal.state).toBe('complete');
    expect(confirmedVal.state === 'complete' && [confirmedVal.count, confirmedVal.of]).toEqual([
      1, 1,
    ]);
    expect(breakdownOf(confirmedInput).citations).toBe(1);
    expect(breakdownOf(confirmedInput).decisions).toHaveLength(1);

    const cutInput = inputOf({ lines: [{ ...noLineIdObs, cut: true }, dest], links });
    const cutVal = reusedOf(cutInput);
    expect(cutVal.state).toBe('partial');
    expect(cutVal.state === 'partial' && cutVal.missed).toEqual([]);
    expect(cutVal.state === 'partial' && cutVal.undecided.map((i) => i.miss)).toEqual([
      'line-missing',
    ]);
    expect(breakdownOf(cutInput).citations).toBe(0);
    expect(breakdownOf(cutInput).unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [PLAN, ['line-missing']],
    ]);
  });

  it('moves a served-but-unnamed note from missed to undecided when an unread destination cites it', () => {
    const passer = at('plans/passer.md', 'a66666666661');
    const unread = at('plans/unread.md', 'a66666666662');
    const unreadWrite = written(unread, `${S3}.1`, '2026-03-04T10:00:00Z', {
      category: 'decision',
    });
    const base = inputOf({
      lines: [
        written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
        written(passer, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', passer, { vault: VAULT, note: BERTH.note }),
        link('evidence', unread, { vault: VAULT, note: BERTH.note }),
        link('relation', unread, BERTH, 'mentions'),
      ],
    });
    const input: ValueInput = {
      ...base,
      writes:
        base.writes.state === 'read'
          ? { ...base.writes, records: [...base.writes.records, unreadWrite.write] }
          : base.writes,
    };
    const value = reusedOf(input);
    expect(value.state).toBe('partial');
    expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
    expect(value.state === 'partial' && value.missed).toEqual([]);
    expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
      'line-missing',
    ]);
    expect(breakdownOf(input).citations).toBe(0);
    expect(breakdownOf(input).unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
      [unread, ['missing-line']],
    ]);
  });

  it('excludes non-cut human lines with no write_id while honoring session IDs on session-stamped lines', () => {
    const handEdited: ObsLine = {
      ...written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }).obs,
      author: {
        id: '00000000',
        kind: 'human',
        actor: 'person:ada',
        chain: ['person:ada'],
        owners: {},
        identity_trust: 'local',
        origin: 'record',
      },
    };
    delete handEdited.write_id;
    const input = inputOf({
      lines: [
        handEdited,
        written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' }),
      ],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, BERTH, 'mentions'),
      ],
    });
    const value = reusedOf(input);
    expect(value.state).toBe('complete');
    expect(breakdownOf(input).citations).toBe(0);
    expect(breakdownOf(input).unresolved).toEqual([]);
  });

  // ---- after the adjudication of the pull request: each case in both input orders ----

  const NAMES_BERTH = [
    link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
    link('relation', PLAN, BERTH, 'mentions'),
  ];

  /** The records, with writes the log lists and no line was read for. */
  function withLog(input: ValueInput, log: ReadonlyArray<ReturnType<typeof written>>): ValueInput {
    if (input.writes.state !== 'read') throw new Error('the writes were not read');
    const writes = log.map(({ write }) => write);
    return { ...input, writes: { ...input.writes, records: [...writes, ...input.writes.records] } };
  }

  it('leaves a decision unresolved when an earlier selected write of its line was not read, in both orders', () => {
    const source = written(BERTH, `${S1}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    // The log lists two writes of the decision line. The read returned the later one only.
    const kept = written(PLAN, `${S2}.1`, '2026-03-04T10:00:00Z', { category: 'decision' });
    const make = (
      gone: ReturnType<typeof written>,
      read: ReturnType<typeof written>,
      goneFirst: boolean,
    ): ValueInput => {
      const base = inputOf({ lines: [source, read], links: NAMES_BERTH });
      if (base.writes.state !== 'read') throw new Error('the writes were not read');
      const records = base.writes.records;
      const refs = [
        { ...PLAN, write_id: gone.write.write_id },
        { ...PLAN, write_id: read.write.write_id },
      ];
      return {
        ...base,
        writes: {
          ...base.writes,
          records: goneFirst ? [gone.write, ...records] : [...records, gone.write],
        },
        destinationWrites: goneFirst ? refs : [...refs].reverse(),
      };
    };

    // The lost write is the source's own session: read alone, the later copy by another
    // session would count as one decision.
    const own = written(PLAN, `${S1}.2`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const verifiedOnly: ValueInput = {
      ...inputOf({ lines: [source, kept], links: NAMES_BERTH }),
      destinationWrites: [{ ...PLAN, write_id: `${S2}.1` }],
    };
    expect(breakdownOf(verifiedOnly).decisions).toHaveLength(1);
    for (const goneFirst of [true, false]) {
      const input = make(own, kept, goneFirst);
      const value = reusedOf(input);
      expect(value.state).toBe('partial');
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
        'line-missing',
      ]);
      const breakdown = breakdownOf(input);
      expect(breakdown.citations).toBe(0);
      expect(breakdown.decisions).toEqual([]);
      expect(breakdown.unresolved).toEqual([
        {
          key: `${PLAN.vault}\u0000${PLAN.note}\u0000${PLAN.line_id}`,
          place: PLAN,
          category: 'decision',
          unresolvedReasons: ['missing-write'],
          citations: [
            {
              relation: 'mentions',
              target: BERTH,
              write_id: `${S1}.1`,
              t: '2026-03-04T08:00:00.000Z',
              unresolvedReason: 'missing-write',
            },
          ],
        },
      ]);
    }
    expect(reusedOf(make(own, kept, true))).toEqual(reusedOf(make(own, kept, false)));

    // The other way round: the lost earlier write is another session's, the copy that
    // was read is the source's own. Nothing is confirmed and nothing is ruled out.
    const others = written(PLAN, `${S3}.1`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const ownLater = written(PLAN, `${S1}.2`, '2026-03-04T10:00:00Z', { category: 'decision' });
    for (const goneFirst of [true, false]) {
      const breakdown = breakdownOf(make(others, ownLater, goneFirst));
      expect(breakdown.citations).toBe(0);
      expect(breakdown.unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
        [PLAN, ['missing-write']],
      ]);
    }

    // A write after the one that was read cannot be the first: the decision stands.
    const later = written(PLAN, `${S1}.2`, '2026-03-04T11:00:00Z', { category: 'decision' });
    // Every write of the line, read or not, is the source's own session: ruled out.
    const ownRead = written(PLAN, `${S1}.3`, '2026-03-04T10:00:00Z', { category: 'decision' });
    for (const goneFirst of [true, false]) {
      const stands = breakdownOf(make(later, kept, goneFirst));
      expect(stands.decisions.map((g) => [g.place, g.write_id])).toEqual([[PLAN, `${S2}.1`]]);
      expect(stands.unresolved).toEqual([]);
      const ruledOut = reusedOf(make(own, ownRead, goneFirst));
      expect(ruledOut.state).toBe('complete');
      expect(ruledOut.state === 'complete' && ruledOut.breakdown?.citations).toBe(0);
      expect(ruledOut.state === 'complete' && ruledOut.breakdown?.unresolved).toEqual([]);
    }
  });

  it('judges an unread destination by every write that can be its first, in both orders', () => {
    const source = written(BERTH, `${S1}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    // The decision line was linked and then not read. Two sessions wrote it in one second:
    // the source's own, which rules the citation out, and another, which does not.
    const own = written(PLAN, `${S1}.2`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const others = written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const base = inputOf({ lines: [source], links: NAMES_BERTH });
    const results = [
      [own, others],
      [others, own],
    ].map((log) => reusedOf(withLog(base, log)));
    for (const value of results) {
      expect(value.state).toBe('partial');
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
        'line-missing',
      ]);
      expect(value.state === 'partial' && value.breakdown?.citations).toBe(0);
      // One group, and no write named for it: either of the two may be the first.
      expect(value.state === 'partial' && value.breakdown?.unresolved).toEqual([
        {
          key: `${PLAN.vault}\u0000${PLAN.note}\u0000${PLAN.line_id}`,
          place: PLAN,
          unresolvedReasons: ['missing-line'],
          citations: [
            {
              relation: 'mentions',
              target: BERTH,
              write_id: `${S1}.1`,
              t: '2026-03-04T08:00:00.000Z',
              unresolvedReason: 'missing-line',
            },
          ],
        },
      ]);
    }
    expect(results[0]).toEqual(results[1]);

    // When both writes are the source's own session, the negative is complete in both orders.
    const ownAgain = written(PLAN, `${S1}.3`, '2026-03-04T09:00:00Z', { category: 'decision' });
    for (const log of [
      [own, ownAgain],
      [ownAgain, own],
    ]) {
      const value = reusedOf(withLog(base, log));
      expect(value.state).toBe('complete');
      expect(value.state === 'complete' && value.breakdown?.unresolved).toEqual([]);
    }

    // One session wrote the unread line twice in one second, and the cited note between
    // the two. Neither write was read, so either may be the one that stands: by the first
    // the note was not yet its own, by the second it was. No write is named.
    const earlierRule = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const berthTwo = at(BERTH.note, '111111111112');
    const first = written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const between = written(berthTwo, `${S2}.2`, '2026-03-04T09:00:00Z', { category: 'rule' });
    const again = written(PLAN, `${S2}.3`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const wholeNote = inputOf({
      lines: [earlierRule, between],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, { vault: VAULT, note: BERTH.note }, 'mentions'),
      ],
    });
    for (const log of [
      [first, again],
      [again, first],
    ]) {
      const unresolved = breakdownOf(withLog(wholeNote, log)).unresolved;
      expect(unresolved.map((g) => [g.place, g.write_id, g.unresolvedReasons])).toEqual([
        [PLAN, undefined, ['missing-line']],
      ]);
    }
  });

  it('counts a miss that every tied writer of the line shows as definite, in both orders', () => {
    const source = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    // Two sessions wrote the line in one second. Both were served the rule and neither names it.
    const two = foundAt(
      written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      12,
    );
    const three = foundAt(
      written(PLAN, `${S3}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      13,
    );
    const served = [12, 13].map((row) =>
      linkFrom(row, 'evidence', PLAN, { vault: VAULT, note: BERTH.note }),
    );
    const results = [
      [two, three],
      [three, two],
    ].map((pair) => reusedOf(inputOf({ lines: [source, ...pair], links: served })));
    for (const value of results) {
      expect(value.state).toBe('complete');
      expect(value.state === 'complete' && [value.count, value.of]).toEqual([0, 1]);
      expect(value.state === 'complete' && value.missed.map((i) => [i.place, i.miss])).toEqual([
        [{ vault: VAULT, note: BERTH.note }, 'not-named'],
      ]);
      expect(value.state === 'complete' && value.undecided).toEqual([]);
    }
    expect(results[0]).toEqual(results[1]);

    // Tied writers that do not agree leave it open: to the source's own session the rule
    // is no memory of another session.
    const own = foundAt(
      written(PLAN, `${S1}.2`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      13,
    );
    for (const pair of [
      [own, two],
      [two, own],
    ]) {
      const value = reusedOf(inputOf({ lines: [source, ...pair], links: served }));
      expect(value.state).toBe('partial');
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
        'time-unknown',
      ]);
    }
  });

  it('names no write for a source that several writes may have made first, in both orders', () => {
    // Two other sessions wrote the rule in one second. Either is an earlier source.
    const one = written(BERTH, `${S1}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    const three = written(BERTH, `${S3}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    const dest = written(PLAN, `${S2}.1`, '2026-03-04T10:00:00Z', { category: 'decision' });
    const results = [
      [one, three],
      [three, one],
    ].map((pair) => reusedOf(inputOf({ lines: [...pair, dest], links: NAMES_BERTH })));
    for (const value of results) {
      expect(value.state).toBe('complete');
      expect(value.state === 'complete' && [value.count, value.of]).toEqual([1, 1]);
      // The citation keeps its link to the line. It gives neither write as the source.
      expect(value.state === 'complete' && value.breakdown?.decisions).toEqual([
        {
          key: `${PLAN.vault}\u0000${PLAN.note}\u0000${PLAN.line_id}`,
          place: PLAN,
          category: 'decision',
          write_id: `${S2}.1`,
          t: '2026-03-04T10:00:00.000Z',
          citations: [{ relation: 'mentions', target: BERTH }],
        },
      ]);
      // The records behind the count show every write that may be the source.
      const memories =
        value.state === 'complete'
          ? value.counted.flatMap((i) => i.cited.filter((c) => c.kind === 'place'))
          : [];
      expect(
        memories.filter((c) => c.role === 'memory').map((c) => [c.line_id, c.write_id]),
      ).toEqual([
        [BERTH.line_id, `${S1}.1`],
        [BERTH.line_id, `${S3}.1`],
      ]);
    }
    expect(results[0]).toEqual(results[1]);

    // One write alone made the source: it is named, with its time.
    const single = breakdownOf(inputOf({ lines: [one, dest], links: NAMES_BERTH }));
    expect(single.decisions[0]?.citations).toEqual([
      { relation: 'mentions', target: BERTH, write_id: `${S1}.1`, t: '2026-03-04T08:00:00.000Z' },
    ]);

    // Tied sources that disagree stay unresolved, and no write is named there either.
    const same = written(BERTH, `${S2}.1`, '2026-03-04T08:00:00Z', { category: 'rule' });
    const later = written(PLAN, `${S2}.2`, '2026-03-04T10:00:00Z', { category: 'decision' });
    for (const pair of [
      [one, same],
      [same, one],
    ]) {
      const breakdown = breakdownOf(inputOf({ lines: [...pair, later], links: NAMES_BERTH }));
      expect(breakdown.unresolved.map((g) => g.citations)).toEqual([
        [{ relation: 'mentions', target: BERTH, unresolvedReason: 'time-unknown' }],
      ]);
    }
  });

  it('takes the first of one session\u2019s writes in a second by their numbers, in both orders', () => {
    // Another session wrote the rule note a day before. Then, within one second, session
    // two wrote the decision citing the whole note, wrote to that note, and wrote the
    // decision again. When it first wrote the decision, the note was not yet its own.
    const earlier = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const berthTwo = at(BERTH.note, '111111111112');
    const twice = (one: string, two: string) =>
      [one, two].map((id, i) =>
        foundAt(written(PLAN, id, '2026-03-04T09:00:00Z', { category: 'decision' }), 12 + i),
      ) as [ReturnType<typeof written>, ReturnType<typeof written>];
    const [first, again] = twice(`${S2}.1`, `${S2}.3`);
    const between = written(berthTwo, `${S2}.2`, '2026-03-04T09:00:00Z', { category: 'rule' });
    // The first writing, at line 12, was served the note and names it.
    const links = [
      linkFrom(12, 'evidence', PLAN, { vault: VAULT, note: BERTH.note }),
      linkFrom(12, 'relation', PLAN, { vault: VAULT, note: BERTH.note }, 'mentions'),
    ];
    const results = [
      [earlier, first, between, again],
      [again, between, first, earlier],
    ].map((lines) => reusedOf(inputOf({ lines, links })));
    for (const value of results) {
      expect(value.state).toBe('complete');
      expect(value.state === 'complete' && [value.count, value.of]).toEqual([1, 1]);
      const breakdown = value.state === 'complete' ? value.breakdown : undefined;
      expect(breakdown?.citations).toBe(1);
      expect(breakdown?.decisions.map((g) => [g.place, g.write_id, g.citations])).toEqual([
        [PLAN, `${S2}.1`, [{ relation: 'mentions', target: { vault: VAULT, note: BERTH.note } }]],
      ]);
      expect(breakdown?.unresolved).toEqual([]);
    }

    // The numbers count as numbers: write 9 is before write 10.
    const [ninth, eleventh] = twice(`${S2}.9`, `${S2}.11`);
    const tenth = written(berthTwo, `${S2}.10`, '2026-03-04T09:00:00Z', { category: 'rule' });
    for (const lines of [
      [earlier, ninth, tenth, eleventh],
      [eleventh, tenth, ninth, earlier],
    ]) {
      const breakdown = breakdownOf(inputOf({ lines, links }));
      expect(breakdown.decisions.map((g) => [g.place, g.write_id])).toEqual([[PLAN, `${S2}.9`]]);
      expect(breakdown.unresolved).toEqual([]);
    }

    // The same holds for a source: its session's first write of the line is the one cited.
    const sourceAgain = written(BERTH, `${S1}.2`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const dest = written(PLAN, `${S2}.1`, '2026-03-04T10:00:00Z', { category: 'decision' });
    for (const lines of [
      [earlier, sourceAgain, dest],
      [sourceAgain, earlier, dest],
    ]) {
      const breakdown = breakdownOf(inputOf({ lines, links: NAMES_BERTH }));
      expect(breakdown.decisions[0]?.citations).toEqual([
        { relation: 'mentions', target: BERTH, write_id: `${S1}.1`, t: '2026-03-03T08:00:00.000Z' },
      ]);
    }
  });

  // `read` says at which line of the note it found each writing of a line, and `links`
  // says for each edge which line it leaves. Two writings of the same words share a
  // `line_id` and stand on two lines.
  function foundAt(line: ReturnType<typeof written>, row: number): ReturnType<typeof written> {
    return { ...line, obs: { ...line.obs, loc: { ...line.obs.loc, lines: [row, row] } } };
  }

  function linkFrom(
    row: number,
    kind: Link['kind'],
    from: Parameters<typeof link>[1],
    to: Parameters<typeof link>[2],
    name?: string,
  ): Link {
    return { ...link(kind, from, to, name), from: { ...loc(from), lines: [row, row] } };
  }

  /** Every order of the lines with every order of the links. */
  function inBothOrders(
    lines: ReadonlyArray<ReturnType<typeof written>>,
    links: readonly Link[],
  ): ValueInput[] {
    return [lines, [...lines].reverse()].flatMap((l) =>
      [links, [...links].reverse()].map((k) => inputOf({ lines: [...l], links: [...k] })),
    );
  }

  it('credits the first writing of a decision with nothing a later one was served, in both orders', () => {
    // Another session wrote the rule note a day before. Then, within one second, session
    // two wrote the decision naming the whole note before it had read it, read the note
    // and wrote to it, and wrote the decision again. Only the second writing was served
    // the note, and by then the note was the session's own: neither write qualifies.
    const earlier = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const berthTwo = at(BERTH.note, '111111111112');
    const first = foundAt(
      written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      12,
    );
    const between = written(berthTwo, `${S2}.2`, '2026-03-04T09:00:00Z', { category: 'rule' });
    const again = foundAt(
      written(PLAN, `${S2}.3`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      13,
    );
    const rule = { vault: VAULT, note: BERTH.note };
    const names = [
      linkFrom(12, 'relation', PLAN, rule, 'mentions'),
      linkFrom(13, 'relation', PLAN, rule, 'mentions'),
    ];
    const lines = [earlier, first, between, again];
    const laterServed = inBothOrders(lines, [...names, linkFrom(13, 'evidence', PLAN, rule)]);
    const results = laterServed.map(reusedOf);
    for (const value of results) {
      expect(value.state).toBe('partial');
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      const breakdown = value.state === 'partial' ? value.breakdown : undefined;
      expect(breakdown?.citations).toBe(0);
      expect(breakdown?.decisions).toEqual([]);
      expect(breakdown?.decisionCitations).toBe(0);
      expect(breakdown?.unresolved).toEqual([]);
      // The first writing names the note, and no record shows that its writer was served it.
      expect(value.state === 'partial' && value.undecided.map((i) => [i.place, i.miss])).toEqual([
        [rule, 'not-served'],
      ]);
    }
    for (const value of results) expect(value).toEqual(results[0]);

    // As a server records it, the session's line in the rule note was served that note as
    // well and names nothing, and the later decision was served its own note. The rule note
    // is then a memory served and not named, and still no citation.
    const recorded = inBothOrders(
      [foundAt(earlier, 12), first, foundAt(between, 13), again],
      [
        ...names,
        linkFrom(13, 'evidence', PLAN, rule),
        linkFrom(13, 'evidence', PLAN, { vault: VAULT, note: PLAN.note }),
        linkFrom(13, 'evidence', berthTwo, rule),
      ],
    );
    for (const input of recorded) {
      const value = reusedOf(input);
      expect(value.state).toBe('complete');
      expect(value.state === 'complete' && [value.count, value.of]).toEqual([0, 1]);
      expect(value.state === 'complete' && value.missed.map((i) => [i.place, i.miss])).toEqual([
        [rule, 'not-named'],
      ]);
      expect(value.state === 'complete' && value.breakdown?.citations).toBe(0);
      expect(value.state === 'complete' && value.breakdown?.decisions).toEqual([]);
      expect(value.state === 'complete' && value.breakdown?.unresolved).toEqual([]);
    }

    // Control: the first writing was served the note, when it was not yet the session's own.
    for (const evidence of [
      [linkFrom(12, 'evidence', PLAN, rule)],
      [linkFrom(12, 'evidence', PLAN, rule), linkFrom(13, 'evidence', PLAN, rule)],
    ]) {
      for (const input of inBothOrders(lines, [...names, ...evidence])) {
        const value = reusedOf(input);
        expect(value.state).toBe('complete');
        expect(value.state === 'complete' && [value.count, value.of]).toEqual([1, 1]);
        const breakdown = value.state === 'complete' ? value.breakdown : undefined;
        expect(breakdown?.citations).toBe(1);
        expect(breakdown?.decisions.map((g) => [g.place, g.write_id, g.citations])).toEqual([
          [PLAN, `${S2}.1`, [{ relation: 'mentions', target: rule }]],
        ]);
        expect(breakdown?.unresolved).toEqual([]);
      }
    }

    // What the first writing does not name is no citation of its, whatever the later one names.
    const onlyLaterNames = inBothOrders(lines, [
      linkFrom(13, 'relation', PLAN, rule, 'mentions'),
      linkFrom(12, 'evidence', PLAN, rule),
      linkFrom(13, 'evidence', PLAN, rule),
    ]);
    for (const input of onlyLaterNames) {
      const value = reusedOf(input);
      expect(value.state).toBe('complete');
      expect(value.state === 'complete' && [value.count, value.of]).toEqual([0, 1]);
      expect(value.state === 'complete' && value.missed.map((i) => i.miss)).toEqual(['not-named']);
      expect(value.state === 'complete' && value.breakdown?.citations).toBe(0);
      expect(value.state === 'complete' && value.breakdown?.unresolved).toEqual([]);
    }
  });

  it('leaves a decision open when only one of two tied writers of it was served the source, in both orders', () => {
    const source = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    // Two sessions wrote the decision in one second, and both name the rule.
    const two = foundAt(
      written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      12,
    );
    const three = foundAt(
      written(PLAN, `${S3}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      13,
    );
    const names = [
      linkFrom(12, 'relation', PLAN, BERTH, 'mentions'),
      linkFrom(13, 'relation', PLAN, BERTH, 'mentions'),
    ];
    const rule = { vault: VAULT, note: BERTH.note };
    for (const row of [12, 13]) {
      const inputs = inBothOrders(
        [source, two, three],
        [...names, linkFrom(row, 'evidence', PLAN, rule)],
      );
      const results = inputs.map(reusedOf);
      for (const value of results) {
        expect(value.state).toBe('partial');
        expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
        const breakdown = value.state === 'partial' ? value.breakdown : undefined;
        expect(breakdown?.citations).toBe(0);
        expect(breakdown?.decisions).toEqual([]);
        expect(breakdown?.unresolved.map((g) => [g.place, g.write_id, g.citations])).toEqual([
          [
            PLAN,
            undefined,
            [
              {
                relation: 'mentions',
                target: BERTH,
                write_id: `${S1}.1`,
                t: '2026-03-03T08:00:00.000Z',
                unresolvedReason: 'time-unknown',
              },
            ],
          ],
        ]);
        expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
          'time-unknown',
        ]);
        // In the records only the writer that was served the rule and names it has the
        // line as "Used in". The other wrote it.
        const used = row === 12 ? S2 : S3;
        const parts = value.state === 'partial' ? (value.undecided[0]?.cited ?? []) : [];
        expect(
          parts.flatMap((c) => (c.kind === 'place' ? [`${c.role} ${String(c.write_id)}`] : [])),
        ).toEqual([
          `memory ${S1}.1`,
          `${used === S2 ? 'used-in' : 'write'} ${S2}.1`,
          `${used === S3 ? 'used-in' : 'write'} ${S3}.1`,
        ]);
      }
      for (const value of results) expect(value).toEqual(results[0]);
    }

    // Naming is one write's as well: both were served the rule and only one names it.
    for (const row of [12, 13]) {
      const results = inBothOrders(
        [source, two, three],
        [
          linkFrom(row, 'relation', PLAN, BERTH, 'mentions'),
          linkFrom(12, 'evidence', PLAN, rule),
          linkFrom(13, 'evidence', PLAN, rule),
        ],
      ).map(reusedOf);
      for (const value of results) {
        expect(value.state).toBe('partial');
        expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
        expect(value.state === 'partial' && value.breakdown?.decisions).toEqual([]);
        expect(
          value.state === 'partial' && value.breakdown?.unresolved.map((g) => g.unresolvedReasons),
        ).toEqual([['time-unknown']]);
        expect(value).toEqual(results[0]);
      }
    }

    // Control: both were served it, so each of them confirms the citation by itself.
    const both = inBothOrders(
      [source, two, three],
      [...names, linkFrom(12, 'evidence', PLAN, rule), linkFrom(13, 'evidence', PLAN, rule)],
    );
    for (const input of both) {
      const value = reusedOf(input);
      expect(value.state).toBe('complete');
      expect(value.state === 'complete' && [value.count, value.of]).toEqual([1, 1]);
      expect(value.state === 'complete' && value.breakdown?.decisions).toHaveLength(1);
      expect(value.state === 'complete' && value.breakdown?.unresolved).toEqual([]);
    }
  });

  it('counts no definite miss when only one of two tied writers was served the note, in both orders', () => {
    const source = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    // Two sessions wrote the same line in one second, and neither names the rule.
    const two = foundAt(
      written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      12,
    );
    const three = foundAt(
      written(PLAN, `${S3}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      13,
    );
    const rule = { vault: VAULT, note: BERTH.note };
    // Only the later copy was served the rule, and then only the earlier one.
    for (const row of [13, 12]) {
      const inputs = inBothOrders([source, two, three], [linkFrom(row, 'evidence', PLAN, rule)]);
      const results = inputs.map(reusedOf);
      for (const value of results) {
        expect(value.state).toBe('partial');
        expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
        expect(value.state === 'partial' && value.missed).toEqual([]);
        expect(value.state === 'partial' && value.undecided.map((i) => [i.place, i.miss])).toEqual([
          [rule, 'time-unknown'],
        ]);
        expect(value.state === 'partial' && value.breakdown?.citations).toBe(0);
      }
      for (const value of results) expect(value).toEqual(results[0]);
    }

    // Control: both were served it. Each shows the miss by itself, so it is definite.
    const both = inBothOrders(
      [source, two, three],
      [linkFrom(12, 'evidence', PLAN, rule), linkFrom(13, 'evidence', PLAN, rule)],
    );
    for (const input of both) {
      const value = reusedOf(input);
      expect(value.state).toBe('complete');
      expect(value.state === 'complete' && [value.count, value.of]).toEqual([0, 1]);
      expect(value.state === 'complete' && value.missed.map((i) => [i.place, i.miss])).toEqual([
        [rule, 'not-named'],
      ]);
      expect(value.state === 'complete' && value.undecided).toEqual([]);
    }
  });

  it('leaves an edge found in another version of the note with no writing, and counts nothing', () => {
    // A line was added above between `links` and `read`: the edges give line 12 of the old
    // text and the read finds the decision at line 13 of the new one. Whether line 12 then
    // was this writing is not on record, so it is neither a citation nor a definite no.
    const source = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const dest = foundAt(
      written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      13,
    );
    const old = `sha256:${'1'.repeat(64)}`;
    const elsewhere = (from: Partial<Link['from']>) =>
      NAMES_BERTH.map((edge): Link => ({ ...edge, from: { ...loc(PLAN), ...from } }));
    for (const links of [
      elsewhere({ checksum: old, lines: [12, 12] }),
      // The same lines in another version say no more.
      elsewhere({ checksum: old, lines: [13, 13] }),
      // Nor does an edge that gives no version, or no lines.
      elsewhere({ checksum: '', lines: [13, 13] }),
      NAMES_BERTH.map((edge) => ({ ...edge, from: { ...PLAN, checksum: loc(PLAN).checksum } })),
    ]) {
      const value = reusedOf(inputOf({ lines: [source, dest], links }));
      expect(value.state).toBe('partial');
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
        'evidence-unplaced',
      ]);
      const breakdown = value.state === 'partial' ? value.breakdown : undefined;
      expect(breakdown?.citations).toBe(0);
      expect(breakdown?.decisions).toEqual([]);
      expect(breakdown?.unresolved.map((g) => [g.place, g.unresolvedReasons])).toEqual([
        [PLAN, ['evidence-unplaced']],
      ]);
    }

    // In one version of the note the lines decide: an edge out of line 12 is not of the
    // writing at line 13.
    const same = NAMES_BERTH.map((edge) => ({
      ...edge,
      from: { ...loc(PLAN), lines: [12, 12] as [number, number] },
    }));
    const none = reusedOf(inputOf({ lines: [source, dest], links: same }));
    expect(none.state).toBe('complete');
    expect(none.state === 'complete' && [none.count, none.of]).toEqual([0, 0]);
    expect(none.state === 'complete' && none.breakdown?.citations).toBe(0);
  });

  it('gives the same reason for an open note whatever order its records came in', () => {
    // The decision names two lines of the rule note: one written in the same second, and
    // one that was not read. Two reasons hold, and one is given.
    const tied = written(BERTH, `${S1}.1`, '2026-03-04T09:00:00Z', { category: 'rule' });
    const unread = at(BERTH.note, '111111111119');
    const decision = written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const served = link('evidence', PLAN, { vault: VAULT, note: BERTH.note });
    const names = [
      link('relation', PLAN, BERTH, 'mentions'),
      link('relation', PLAN, unread, 'mentions'),
    ];
    for (const links of [names, [...names].reverse()]) {
      const value = reusedOf(inputOf({ lines: [tied, decision], links: [served, ...links] }));
      expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
        'line-missing',
      ]);
    }

    // Two lines leave the same note open, each for its own reason.
    const quay = at('plans/quay.md', '888888888888');
    const second = written(quay, `${S3}.1`, '2026-03-04T10:00:00Z', { category: 'decision' });
    const links = [
      served,
      link('relation', PLAN, BERTH, 'mentions'),
      link('evidence', quay, { vault: VAULT, note: BERTH.note }),
      link('relation', quay, unread, 'mentions'),
    ];
    for (const lines of [
      [tied, decision, second],
      [second, decision, tied],
    ]) {
      const value = reusedOf(inputOf({ lines, links }));
      expect(value.state === 'partial' && value.undecided.map((i) => [i.key, i.miss])).toEqual([
        [`${VAULT}\u0000${BERTH.note}`, 'line-missing'],
      ]);
    }
  });

  it('leaves a served note open when a line has no session to compare', () => {
    const rule = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const decision = written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const served = [link('evidence', PLAN, { vault: VAULT, note: BERTH.note })];
    const unsigned = (line: ReturnType<typeof written>): ObsLine => {
      const obs = { ...line.obs };
      delete obs.write_id;
      return obs;
    };
    // Served the note and naming nothing in it: a miss when another session wrote the note
    // before. An agent's line with no write id may be any session's, on either side.
    for (const lines of [
      [unsigned(rule), decision],
      [rule, unsigned(decision)],
    ]) {
      const value = reusedOf(inputOf({ lines, links: served }));
      expect(value.state).toBe('partial');
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
        'session-unknown',
      ]);
    }
    // With both on record it is a miss.
    const known = reusedOf(inputOf({ lines: [rule, decision], links: served }));
    expect(known.state === 'complete' && [known.count, known.of]).toEqual([0, 1]);
    // Whose the destination is cannot matter when the note holds only a line a person
    // wrote by hand, or only lines written after it: then the note is nothing to it.
    const person = unsigned({ ...rule, obs: byPerson(rule) });
    const later = written(BERTH, `${S1}.1`, '2026-03-07T08:00:00Z', { category: 'rule' });
    for (const lines of [
      [person, unsigned(decision)],
      [later, unsigned(decision)],
    ]) {
      const value = reusedOf(inputOf({ lines, links: served }));
      expect(value.state === 'complete' && [value.count, value.of]).toEqual([0, 0]);
    }
  });

  it('does not take a shortened line of a person for one written by hand', () => {
    const rule = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const beside = byPerson(
      written(at(BERTH.note, '111111111113'), `${S3}.9`, '2026-03-03T07:00:00Z'),
    );
    delete beside.write_id;
    const decision = written(PLAN, `${S2}.2`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const links = [
      link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
      link('relation', PLAN, { vault: VAULT, note: BERTH.note }, 'mentions'),
    ];
    // The decision names the whole note. A person's line with no write is no session's, and
    // the citation of the other session's rule counts.
    const whole = reusedOf(inputOf({ lines: [rule, beside, decision], links }));
    expect(whole.state === 'complete' && [whole.count, whole.of]).toEqual([1, 1]);
    // Shortened by the server, the same line may be an earlier write of this session, and
    // then the note was its own.
    for (const lines of [
      [rule, { ...beside, cut: true as const }, decision],
      [decision, { ...beside, cut: true as const }, rule],
    ]) {
      const value = reusedOf(inputOf({ lines, links }));
      expect(value.state).toBe('partial');
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      expect(breakdownOf(inputOf({ lines, links }))).toMatchObject({
        citations: 0,
        decisions: [],
        unresolved: [{ place: PLAN, unresolvedReasons: ['session-unknown'] }],
      });
    }
  });

  it('keeps open what one tied writer names when only the other was served the note', () => {
    // The rule's own session and another wrote the decision in one second, and both name
    // the rule. Only the rule's session was served the rule note: to it the rule is no
    // memory of another session, and the other names what no record shows it was served.
    const rule = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const own = foundAt(
      written(PLAN, `${S1}.2`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      12,
    );
    const other = foundAt(
      written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }),
      13,
    );
    const links = [
      linkFrom(12, 'relation', PLAN, BERTH, 'mentions'),
      linkFrom(13, 'relation', PLAN, BERTH, 'mentions'),
      linkFrom(12, 'evidence', PLAN, { vault: VAULT, note: BERTH.note }),
    ];
    const results = inBothOrders([rule, own, other], links).map(reusedOf);
    for (const value of results) {
      expect(value.state).toBe('partial');
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
        'time-unknown',
      ]);
      // Neither is listed as having used the note: one was served it, the other wrote.
      const parts = value.state === 'partial' ? (value.undecided[0]?.cited ?? []) : [];
      expect(
        parts.flatMap((c) => (c.kind === 'place' ? [`${c.role} ${String(c.write_id)}`] : [])),
      ).toEqual([`memory ${S1}.1`, `served ${S1}.2`, `write ${S2}.1`]);
      expect(value).toEqual(results[0]);
    }
    // Alone, the other writer names it and was not served it, and its line is the one listed.
    const alone = reusedOf(inputOf({ lines: [rule, other], links: links.slice(1, 2) }));
    expect(alone.state === 'partial' && alone.undecided.map((i) => i.miss)).toEqual(['not-served']);
    expect(
      (alone.state === 'partial' ? (alone.undecided[0]?.cited ?? []) : []).flatMap((c) =>
        c.kind === 'place' ? [`${c.role} ${String(c.write_id)}`] : [],
      ),
    ).toEqual([`memory ${S1}.1`, `used-in ${S2}.1`]);
  });

  it('lists a line that only names a note as written, when the note is open for another reason', () => {
    // Another session wrote the rule. One line names it and was not served it. Later two
    // sessions wrote a second line in one second, neither names the rule, and only one of
    // them was served its note: which of the two was first is not on record.
    const rule = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const naming = foundAt(written(FEE, `${S2}.1`, '2026-03-04T08:00:00Z'), 5);
    const S4 = 'dddddddddddd';
    const tied = [
      foundAt(written(PLAN, `${S3}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }), 12),
      foundAt(written(PLAN, `${S4}.1`, '2026-03-04T09:00:00Z', { category: 'decision' }), 13),
    ];
    const names = linkFrom(5, 'relation', FEE, BERTH, 'mentions');
    const served = linkFrom(12, 'evidence', PLAN, { vault: VAULT, note: BERTH.note });
    const parts = (value: Value) =>
      value.state === 'partial'
        ? value.undecided.map((i) => [
            i.miss,
            i.cited
              .flatMap((c) => (c.kind === 'place' ? [`${c.role} ${String(c.write_id)}`] : []))
              .sort(),
          ])
        : [];
    // The entry of the note says one thing, and the naming line has no part in that.
    for (const value of inBothOrders([rule, naming, ...tied], [names, served]).map(reusedOf)) {
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      expect(parts(value)).toEqual([
        ['time-unknown', [`memory ${S1}.1`, `served ${S3}.1`, `write ${S2}.1`, `write ${S4}.1`]],
      ]);
    }
    // With the naming line alone, the entry says that it names the note unserved.
    expect(parts(reusedOf(inputOf({ lines: [rule, naming], links: [names] })))).toEqual([
      ['not-served', [`memory ${S1}.1`, `used-in ${S2}.1`]],
    ]);
  });

  it('dates a line by a whole log that does not list it only when both were read at one moment', () => {
    // A decision of the morning was served the rule note and names it. The note has one
    // line of another session, stamped with the same day, and the log of the day, read to
    // its end, does not list that line's write.
    const since = '2026-03-04T00:00:00Z';
    const noon = '2026-03-04T12:00:00Z';
    const later = '2026-03-04T12:01:00Z';
    const rule = written(BERTH, `${S1}.1`, '2026-03-04T11:00:00Z', { category: 'rule' }).obs;
    const decision = written(PLAN, `${S2}.1`, '2026-03-04T10:00:00Z', { category: 'decision' });
    const note = { vault: VAULT, note: BERTH.note };
    const base = inputOf({
      lines: [rule, decision],
      links: [link('evidence', PLAN, note), link('relation', PLAN, note, 'mentions')],
    });
    const read = (log: string, notes: string): ValueInput => ({
      ...base,
      window: { since, until: noon },
      writes: { state: 'read', since, until: log, records: [decision.write] },
      lines: { ...base.lines, at: notes } as ValueInput['lines'],
      links: { ...base.links, at: notes } as ValueInput['links'],
    });
    // One moment: the line was there, its write is not of the day, so it is older.
    const one = reusedOf(read(noon, noon));
    expect(one.state === 'complete' && [one.count, one.of]).toEqual([1, 1]);
    expect(breakdownOf(read(noon, noon)).decisionCitations).toBe(1);
    // The log read later: the line may be of the day and gone since, with its write. The
    // notes read later: the line may have been written after the log.
    for (const input of [read(later, noon), read(noon, later)]) {
      const value = reusedOf(input);
      expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
      expect(breakdownOf(input)).toMatchObject({
        citations: 0,
        decisions: [],
        unresolved: [{ place: PLAN, unresolvedReasons: ['time-unknown'] }],
      });
    }
  });

  it('leaves a citation of a whole note open when its only other writer is gone from it', () => {
    // The log lists a write of another session to the rule note, and `read` returns nothing
    // of it any more. The decision was served the note and names it as a whole.
    const gone = written(BERTH, `${S1}.1`, '2026-03-03T08:00:00Z', { category: 'rule' });
    const decision = written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const note = { vault: VAULT, note: BERTH.note };
    const served = link('evidence', PLAN, note);
    const cited = withLog(
      inputOf({ lines: [decision], links: [served, link('relation', PLAN, note, 'mentions')] }),
      [gone],
    );
    const value = reusedOf(cited);
    expect(value.state).toBe('partial');
    expect(value.state === 'partial' && [value.count, value.of]).toEqual([0, 0]);
    expect(value.state === 'partial' && value.undecided.map((i) => i.miss)).toEqual([
      'line-missing',
    ]);
    expect(breakdownOf(cited)).toMatchObject({
      citations: 0,
      decisions: [],
      unresolved: [
        {
          place: PLAN,
          write_id: `${S2}.1`,
          unresolvedReasons: ['line-missing'],
          citations: [{ relation: 'mentions', target: note, unresolvedReason: 'line-missing' }],
        },
      ],
    });
    // Served the note and naming nothing in it: no citation is open, and the note is.
    const passed = withLog(inputOf({ lines: [decision], links: [served] }), [gone]);
    expect(breakdownOf(passed).unresolved).toEqual([]);
    const open = reusedOf(passed);
    expect(open.state === 'partial' && [open.count, open.of]).toEqual([0, 0]);
    expect(open.state === 'partial' && open.undecided.map((i) => i.miss)).toEqual(['line-missing']);
    // A line of another session that is still there confirms, whatever else is gone.
    const still = written(at(BERTH.note, '111111111114'), `${S3}.1`, '2026-03-03T07:00:00Z');
    const confirmed = withLog(
      inputOf({
        lines: [still, decision],
        links: [served, link('relation', PLAN, note, 'mentions')],
      }),
      [gone],
    );
    const sure = reusedOf(confirmed);
    expect(sure.state === 'complete' && [sure.count, sure.of]).toEqual([1, 1]);
  });
});
