import type { ObsLine } from '../../api/generated';
import type { Change } from '../effective-changes/compare';
import type { Loaded } from '../load';
import { inScope } from '../scope';
import { isDay } from '../time';

interface Source {
  note: string;
  line: string;
  title: string;
}

export type Check =
  | { status: 'unknown'; approval?: Source; withdrawal?: Source }
  | { status: 'confirm'; approval: Source; withdrawal?: Source }
  | { status: 'covered'; approval: Source }
  | { status: 'late'; approval: Source; from: string }
  | { status: 'gap'; approval: Source; end: string; withdrawal?: Source };

interface Entry extends Source {
  record: ObsLine;
}

const key = (note: string, line: string) => JSON.stringify([note, line]);

function dated({ record }: Entry) {
  const { valid } = record;
  return valid && !valid.cut && isDay(valid.from) && (valid.to === undefined || isDay(valid.to))
    ? valid
    : undefined;
}

const missingSource = ({ record }: Entry) => record.sources.some((s) => !s.resolved || s.cut);

function confirmed({ record }: Entry, today: string) {
  return (
    record.provenance === 'stated' &&
    record.author.kind === 'human' &&
    !record.author.cut &&
    record.written !== undefined &&
    isDay(record.written) &&
    record.written <= today &&
    record.anchors.every((a) => a.drift === 'none' && !a.cut)
  );
}

function checkPeriod(
  approval: Entry,
  index: Map<string, Entry>,
  today: string,
  day: string,
): Check {
  const valid = dated(approval);
  if (!valid || missingSource(approval)) return { status: 'unknown', approval };
  if (!confirmed(approval, today)) return { status: 'confirm', approval };
  // A withdrawal can shorten or cancel a period, never bring its start forward.
  // Report the recorded start without promising the approval will take effect.
  if (valid.from > day) return { status: 'late', approval, from: valid.from };
  let end = valid.to;
  let withdrawal: Entry | undefined;
  // valid.to may retain the approval's own end even when withdrawn earlier.
  // Never use an unread withdrawal's location as a link or its implied date.
  for (const by of approval.record.superseded_by ?? []) {
    const other = by.line_id && index.get(key(by.note, by.line_id));
    if (
      !other ||
      by.cut ||
      by.vault !== approval.record.loc.vault ||
      other.record.loc.checksum !== by.checksum ||
      other.record.category !== 'supersedes'
    ) {
      return { status: 'unknown', approval };
    }
    const period = dated(other);
    if (!period) return { status: 'unknown', approval, withdrawal: other };
    if (period.from > day || (end && end < period.from)) continue;
    if (period.to && period.to <= period.from)
      return { status: 'unknown', approval, withdrawal: other };
    end = period.from;
    withdrawal = other;
  }
  if (withdrawal && missingSource(withdrawal)) return { status: 'unknown', approval, withdrawal };
  if (withdrawal && !confirmed(withdrawal, today))
    return { status: 'confirm', approval, withdrawal };
  // A dated withdrawal can cancel the approval before it ever takes effect.
  // Without that evidence, an empty or reversed period is not usable.
  if (end && end <= valid.from && !withdrawal) {
    return { status: 'unknown', approval };
  }
  if (end && end <= day)
    return { status: 'gap', approval, end, ...(withdrawal ? { withdrawal } : {}) };
  return { status: 'covered', approval };
}

// Only a recorded endorsement of this exact start can cover it. If none
// covers it, missing evidence takes precedence over a conclusive gap.
function combine(a: Check | undefined, b: Check): Check {
  if (!a) return b;
  if (a.status === 'covered' && b.status === 'covered') {
    return key(a.approval.note, a.approval.line) < key(b.approval.note, b.approval.line) ? a : b;
  }
  if (b.status === 'covered') return b;
  if (a.status === 'covered') return a;
  if (a.status === 'unknown') return a;
  if (b.status === 'unknown') return b;
  if (a.status === 'confirm') return a;
  if (b.status === 'confirm') return b;
  if (a.status === 'gap') return b.status === 'gap' && b.end > a.end ? b : a;
  return b.status === 'gap' || b.from < a.from ? b : a;
}

export function approvalChecks(project: Loaded, changes: Change[], today: string) {
  const checks = new Map<Change, Check>();
  const starts = new Map(changes.filter((c) => c.active).map((c) => [key(c.note, c.line), c]));
  if (!starts.size) return checks;
  const { scope } = project;
  const index = new Map<string, Entry>();
  const paths = new Set<string>();
  const titles = new Map<string, string[]>();
  const stems = new Map<string, string[]>();
  function add(names: Map<string, string[]>, name: string, path: string) {
    const known = names.get(name);
    if (known) known.push(path);
    else names.set(name, [path]);
  }
  function named(name: string) {
    if (paths.has(name)) return [name];
    if (paths.has(name + '.md')) return [name + '.md'];
    return titles.get(name) ?? stems.get(name) ?? [];
  }
  function candidates(target: string) {
    const name = target.trim().replace(/^\.\//, '').replace(/^\//, '');
    const exact = named(name);
    const heading = name.indexOf('#');
    return exact.length || heading <= 0 ? exact : named(name.slice(0, heading).trim());
  }
  for (const { vault, path, title } of project.listed) {
    if (!inScope(scope, vault, path)) continue;
    paths.add(path);
    add(titles, title, path);
    add(stems, path.slice(path.lastIndexOf('/') + 1).replace(/\.md$/, ''), path);
  }
  // An unread note can hold a renewal even when it holds no decisions.
  let incomplete = project.gaps.some(
    (g) => g.kind !== 'queue' && (g.kind !== 'cut' || g.what === 'listing' || g.what === 'note'),
  );
  for (const note of project.notes) {
    if (!paths.has(note.path) || note.vault !== scope.vault) continue;
    for (const record of note.lines) {
      const { loc } = record;
      if (loc.vault !== scope.vault || loc.note !== note.path) continue;
      if (!loc.line_id || !loc.lines || !note.text.get(loc.lines[0]) || record.cut || loc.cut) {
        if (record.category === 'endorsed') incomplete = true;
        continue;
      }
      index.set(key(note.path, loc.line_id), {
        note: note.path,
        title: note.title,
        line: loc.line_id,
        record,
      });
    }
  }

  // Pointer targets are vault-local. An id alone can also occur in a copy.
  for (const approval of index.values()) {
    if (approval.record.category !== 'endorsed') continue;
    for (const p of approval.record.pointers) {
      if (p.type !== 'endorses') continue;
      const matches = candidates(p.target).filter((path) => index.has(key(path, p.line_id)));
      for (const path of matches) {
        const change = starts.get(key(path, p.line_id));
        if (!change) continue;
        const result: Check =
          !p.resolved || p.cut || matches.length > 1
            ? { status: 'unknown', approval }
            : checkPeriod(approval, index, today, change.day);
        checks.set(change, combine(checks.get(change), result));
      }
    }
  }
  // Missing notes can hide all evidence, or just a renewal. Keep a
  // readable review link even when we cannot establish coverage.
  if (incomplete) {
    for (const change of starts.values()) {
      const result = checks.get(change);
      if (!result) checks.set(change, { status: 'unknown' });
      else if (result.status !== 'covered' && result.status !== 'unknown') {
        checks.set(change, {
          status: 'unknown',
          approval: result.approval,
          ...('withdrawal' in result ? { withdrawal: result.withdrawal } : {}),
        });
      }
    }
  }
  return checks;
}
