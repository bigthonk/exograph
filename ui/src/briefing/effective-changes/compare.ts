import type { NoteLoc, ObsLine } from '../../api/generated';
import { lineBody } from '../../provenance';
import { replacementStart } from '../../provenance/plain';
import type { RecapWindow } from '../../recap/window';
import type { Loaded } from '../load';
import { inScope } from '../scope';
import { addDays, isDay } from '../time';

interface Entry {
  record: ObsLine;
  raw: string | undefined;
  title: string;
  note: string;
  line: string;
}

export interface Change {
  note: string;
  line: string;
  title: string;
  words: string;
  active: boolean;
  day: string;
  missingSource: boolean;
}

const key = (note: string, line: string) => JSON.stringify([note, line]);

// Compare the same readable records on both days. In particular, a correction
// recorded yesterday can have applied on BOTH days. A stamp is never a boundary.
export function compare(
  project: Loaded,
  checkpoint: string,
  today: string,
  activity?: Pick<RecapWindow, 'changes' | 'late'>,
) {
  const { scope } = project;
  const index = new Map<string, Entry>();
  const decisions = new Set<Entry>();
  const predecessors = new Map<string, number>();
  let uncertain = false;
  for (const note of project.notes) {
    if (!inScope(scope, note.vault, note.path)) continue;
    for (const record of note.lines) {
      const { loc } = record;
      if (loc.vault !== scope.vault || loc.note !== note.path) continue;
      const line = loc.line_id;
      const number = loc.lines?.[0];
      if (!line || record.cut || loc.cut || record.valid?.cut) {
        if (record.category === 'decision' || record.category === 'supersedes') uncertain = true;
        continue;
      }
      const id = key(note.path, line);
      if (index.has(id)) continue;
      const raw = number === undefined ? undefined : note.text.get(number);
      const entry = { record, raw, title: note.title, note: note.path, line };
      index.set(id, entry);
      if (record.category === 'decision') decisions.add(entry);
      for (const by of record.superseded_by ?? []) {
        if (by.vault !== scope.vault || !by.line_id) continue;
        const target = key(by.note, by.line_id);
        predecessors.set(target, (predecessors.get(target) ?? 0) + 1);
      }
    }
  }

  const lookup = (loc: NoteLoc) =>
    loc.vault === scope.vault && loc.line_id ? index.get(key(loc.note, loc.line_id)) : undefined;
  const startOf = (loc: NoteLoc) => lookup(loc)?.record.valid?.from;
  // Follow replacement chains only from decisions. A replacement of a fact
  // or an answer to a question is not itself a decision. Set iteration visits
  // additions once, including where chains meet or loop.
  for (const entry of decisions) {
    for (const loc of entry.record.superseded_by ?? []) {
      const next = lookup(loc);
      if (next?.record.category === 'supersedes') decisions.add(next);
    }
  }
  // A replacement with its predecessor outside this reading could also
  // be a decision. Do not report a definitive absence in that case.
  for (const [id, entry] of index) {
    if (entry.record.category !== 'supersedes' || decisions.has(entry)) continue;
    const targets = entry.record.pointers.filter((p) => p.type === 'supersedes');
    if ((predecessors.get(id) ?? 0) < targets.length) uncertain = true;
  }

  const written = new Set<string>();
  if (activity) {
    for (const row of [...activity.changes, ...activity.late]) {
      if (row.kind !== 'write' || row.vault !== scope.vault) continue;
      for (const line of row.lineIds) written.add(key(row.note, line));
    }
  }

  const changes: Change[] = [];
  const upcoming: Change[] = [];
  const through = addDays(today, 30);
  const scheduled = (day: string) => today < day && day <= through;
  const inRecap = new Map<string, number>();
  for (const { record, raw, note, line, title } of decisions) {
    if (record.provenance !== 'stated') continue;
    const { from, to } = record.valid ?? {};
    const replacement = replacementStart(record, { raw, startOf });
    if (
      !from ||
      !isDay(from) ||
      (to && !isDay(to)) ||
      (record.superseded_by?.length &&
        (!replacement || replacement.latest || !isDay(replacement.day)))
    ) {
      uncertain = true;
      continue;
    }
    // Exclusive end, including an earlier replacement when the server
    // retained the line's own end. An unread replacement may have no date.
    const end = replacement && (!to || replacement.day < to) ? replacement.day : to;
    // A replacement can cancel a decision before it ever takes effect.
    if (end && end <= from) continue;
    const applies = (day: string) => from <= day && (!end || day < end);
    const active = applies(today);
    const changed = applies(checkpoint) !== active;
    if (!changed && !scheduled(from) && !(end && scheduled(end))) continue;
    if (!raw) {
      uncertain = true;
      continue;
    }
    const evidence = {
      note,
      line,
      title,
      words: lineBody(raw),
      missingSource: record.sources.some((source) => !source.resolved),
    };
    // Unlike the comparison, keep both boundaries of a short-lived decision.
    // A write in Activity cannot stand in for a future change.
    if (scheduled(from)) upcoming.push({ ...evidence, active: true, day: from });
    if (end && scheduled(end)) upcoming.push({ ...evidence, active: false, day: end });
    const day = active ? from : end;
    if (!changed || !day) continue;
    // Activity covers additions, never the expiration of an old write.
    if (active && written.has(key(note, line))) {
      inRecap.set(day, (inRecap.get(day) ?? 0) + 1);
      continue;
    }
    changes.push({ ...evidence, active, day });
  }
  changes.sort(
    (a, b) => Number(b.active) - Number(a.active) || (a.day < b.day ? 1 : a.day > b.day ? -1 : 0),
  );
  upcoming.sort((a, b) => a.day.localeCompare(b.day) || Number(a.active) - Number(b.active));
  return { changes, inRecap, uncertain, upcoming, through };
}
