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
    expect(reusedOf(inputExcluded).state).toBe('complete');
    expect(breakdownOf(inputExcluded).unresolved).toEqual([]);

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
    const destS1 = written(PLAN, `${S1}.1`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const destS2 = written(PLAN, `${S2}.2`, '2026-03-04T09:00:00Z', { category: 'decision' });
    const make = (pair: readonly [typeof destS1, typeof destS2]) =>
      inputOf({
        lines: [source, ...pair],
        links: [
          link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
          link('relation', PLAN, BERTH, 'mentions'),
        ],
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
});
