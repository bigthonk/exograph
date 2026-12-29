// A correction of a settlement reaches both sides through that one line. That
// proves the old outcome was replaced, but says nothing about renewed agreement.
import { isDay } from '../../briefing/time';
import { parseLine } from '../../provenance';
import {
  byDay,
  dayOf,
  later,
  settlementHistory,
  type Dispute as History,
  type Index,
  type Line,
} from './records';
import { refKey, refOf, type ConflictStatus } from './types';

export interface Dispute extends History {
  current?: ConflictStatus;
}

const roles = {
  objection: 'New objection',
  replacement: 'Replaced the earlier outcome',
  withdrawal: 'Source withdrawn',
  end: 'Settlement ended',
  adoption: 'Joint correction',
};

interface Change {
  day: string;
  key: string;
  line: Line;
  kind: keyof typeof roles;
}

function incomplete({ record }: Line) {
  return record.cut || record.loc.cut || record.valid?.cut;
}

// The server also derives valid.to from a replacement. In that case use the
// replacement's own write day below, even if it was backdated.
function ownEnd(line: Line) {
  const { valid, superseded_by } = line.record;
  if (!superseded_by?.length || (line.raw && parseLine(line.raw).effective?.to)) return valid?.to;
}

function follow(
  index: Index,
  history: History,
  answers: Map<Line, History[]>,
  withdrawals: Map<string, Line[]>,
): Dispute {
  const { objection, settlements } = history;
  const first = settlements
    .flatMap(({ by, day, claim }) => (day ? [{ key: by.key, day, claim }] : []))
    .sort(byDay)[0];
  if (!first) return settlements.length ? { ...history, state: 'unknown' } : history;

  let uncertain = history.unread || history.undated === true || !index.complete || !index.linked;
  let disputed = false;
  const changes = new Map<string, Change>();
  const outcomes = new Set<Line>();
  let latest = first.key;
  let latestDay = first.day;
  const targets = new Set([objection, first.claim]);
  const record = (line: Line, kind: Change['kind'], day = dayOf(line)) => {
    if (!day || day <= first.day || incomplete(line)) uncertain = true;
    const key = JSON.stringify([line.key, kind]);
    changes.set(key, { line, key, day: day ?? '', kind });
  };
  const adopt = (line: Line) => {
    const day = dayOf(line);
    if (day && day > latestDay) {
      latest = line.key;
      latestDay = day;
    }
    outcomes.add(line);
    if (line.key !== first.key) record(line, 'adoption');
    targets.add(line);
  };
  for (const { by } of settlements) adopt(by);

  // Visit each exact target once, including replacements that are challenged
  // in turn. A fresh objection needs a joint replacement of its own pair.
  const replaced = new Map<Line, Line[]>();
  for (const target of targets) {
    const start = dayOf(target);
    if (!start || incomplete(target)) uncertain = true;
    if ((target === objection || target === first.claim) && start && start > first.day)
      uncertain = true;
    for (const challenge of index.challenges.get(target.key) ?? []) {
      if (!challenge) {
        uncertain = true;
        continue;
      }
      if (challenge === objection || later(index, challenge)) continue;
      const day = dayOf(challenge);
      if (day && day < first.day) continue;
      record(challenge, 'objection');
      if (!start || !day || day <= start || challenge.record.category !== 'contradiction')
        uncertain = true;
      const pairs = answers.get(challenge) ?? [];
      if (pairs.some((d) => d.unread || d.undated)) uncertain = true;
      const joined = pairs.flatMap((d) => d.settlements).filter(({ claim }) => claim === target);
      if (!joined.length) disputed = true;
      for (const answer of joined) {
        if (!day || !answer.day || answer.day <= day) uncertain = true;
        adopt(answer.by);
      }
    }
    if (target === objection || target === first.claim) continue;
    for (const loc of target.record.superseded_by ?? []) {
      if (!index.readable.includes(loc.vault)) continue;
      const ref = refOf(loc);
      const next = ref && index.lines.get(refKey(ref));
      if (!next || loc.cut || loc.checksum !== next.record.loc.checksum) {
        uncertain = true;
        continue;
      }
      if (later(index, next)) continue;
      if (next.record.provenance !== 'stated' || !start || (dayOf(next) ?? '') <= start)
        uncertain = true;
      replaced.set(target, [...(replaced.get(target) ?? []), next]);
      targets.add(next);
    }
  }
  let open = false;
  for (const [target, successors] of replaced) {
    for (const line of successors) {
      if (outcomes.has(line)) continue;
      record(line, 'replacement');
      if (dayOf(line) === latestDay) uncertain = true;
      if (target.key === latest) open = true;
    }
  }
  for (const outcome of outcomes) {
    // A change to an older outcome does not end the later agreement.
    const active = outcome.key === latest;
    if (!active && dayOf(outcome) === latestDay) uncertain = true;
    const end = ownEnd(outcome);
    const to = outcome.record.valid?.to;
    if (to && !end && to <= index.today && !outcome.raw) {
      // Without the text, an end unexplained by the visible corrections could
      // be an independent expiry. Do not call that outcome current.
      const explained = outcome.record.superseded_by?.some((loc) => {
        const ref = refOf(loc);
        return ref && index.lines.get(refKey(ref))?.record.valid?.from === to;
      });
      if (!explained) uncertain = true;
    }
    if (end && !isDay(end)) uncertain = true;
    else if (end && end <= index.today) {
      record(outcome, 'end', end);
      if (active) open = true;
    }

    // The result-impact workflow records the withdrawal separately, citing
    // one whole source. Match the exact visible source, never its title.
    for (const source of index.cites.get(outcome.key) ?? []) {
      for (const line of withdrawals.get(source) ?? []) {
        const { sources, provenance } = line.record;
        const [ref] = sources;
        if (
          provenance !== 'stated' ||
          sources.length !== 1 ||
          !ref?.resolved ||
          ref.at !== undefined ||
          ref.cut
        )
          uncertain = true;
        record(line, 'withdrawal');
        if (active && dayOf(line) === latestDay) uncertain = true;
        if (active && (dayOf(line) ?? '') > latestDay) open = true;
      }
    }
  }

  const ordered = [...changes.values()].sort(byDay);
  // The objection belongs to its original topic, even when a different
  // topic contains the new challenge that reopened it.
  const state = uncertain ? 'unknown' : open || disputed ? 'open' : 'settled';
  return {
    ...history,
    state,
    current: {
      asOf: index.today,
      state,
      evidence: ordered.map(({ line, day, kind }) => ({
        ...line.ref,
        role: day ? `${roles[kind]} on ${day}` : `${roles[kind]}, day unknown`,
      })),
    },
  };
}

export function disputes(index: Index): Dispute[] {
  const history = settlementHistory(index);
  const answers = new Map<Line, History[]>();
  for (const d of history) answers.set(d.objection, [...(answers.get(d.objection) ?? []), d]);
  const withdrawals = new Map<string, Line[]>();
  for (const line of index.lines.values()) {
    if (line.record.category !== 'withdrawal' || later(index, line)) continue;
    for (const source of index.cites.get(line.key) ?? []) {
      withdrawals.set(source, [...(withdrawals.get(source) ?? []), line]);
    }
  }
  return history.map((d) => follow(index, d, answers, withdrawals));
}
