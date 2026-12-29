import type { ObsLine } from '../../api/generated';
import { lineBody, pointerText, textParts } from '../../provenance';
import type { Change } from '../effective-changes/compare';
import type { Loaded } from '../load';
import { inScope, topFolder } from '../scope';
import { isDay } from '../time';

interface Source {
  note: string;
  line: string;
  title: string;
}

export type Check =
  | { status: 'unknown'; approval?: Source; withdrawal?: Source }
  | { status: 'confirm'; approval: Source; withdrawal?: Source; dismissed?: true }
  | { status: 'covered'; approval: Source }
  | { status: 'late'; approval: Source; from: string }
  | { status: 'gap'; approval: Source; end: string; withdrawal?: Source };

interface Entry extends Source {
  record: ObsLine;
  /** The line as the note has it. */
  raw: string;
}

const key = (note: string, line: string) => JSON.stringify([note, line]);

function dated({ record }: Entry) {
  const { valid } = record;
  return valid && !valid.cut && isDay(valid.from) && (valid.to === undefined || isDay(valid.to))
    ? valid
    : undefined;
}

// A citation that leads nowhere, or none of the three kinds of evidence: no `src:`
// citation, no `code://` anchor and no unsourced marker. Review lists such a line as a
// defect. A person's unsourced marker says there is no source, and is evidence.
const missingSource = ({ record }: Entry) =>
  record.sources.some((s) => !s.resolved || s.cut) ||
  (record.sources.length === 0 && record.anchors.length === 0 && record.unsourced === undefined);

// `review/dismiss` appends an `[endorsed]` line whose text starts with Dismissed: a
// person set a review finding about the line aside. That settles the finding. It does
// not approve the decision. The service puts the word in front of every dismissal, and
// `review/accept` takes any text, also one that starts with that word. So the word alone
// does not say which of the two a line is: it is no approval and no lack of one.
const startsDismissed = (raw: string) =>
  /^\s*- \[[^\]]*\]\s+Dismissed/.test(raw) || lineBody(raw).startsWith('Dismissed');

/**
 * Whether `raw` is the line `review/dismiss` writes for `decision` when the person gives
 * no text: Dismissed, a pointer by the note's title, then each `code://` anchor of the
 * line as written, and after that the marks the service adds. That line is a dismissal.
 */
function plainDismissal(raw: string, decision: Entry) {
  const anchors = textParts(decision.raw).flatMap((p) => (p.kind === 'anchor' ? [p.text] : []));
  const text = ['Dismissed', pointerText(decision.title, decision.line), ...anchors].join(' ');
  const line = `- [endorsed] ${text}`;
  return raw.startsWith(line + ' #stated (by:') && lineBody(raw) === lineBody(line);
}

/** Path order as the server keeps it: by code point. */
function before(a: string, b: string) {
  const x = Array.from(a);
  const y = Array.from(b);
  for (let i = 0; i < x.length && i < y.length; i += 1) {
    const d = (x[i]?.codePointAt(0) ?? 0) - (y[i]?.codePointAt(0) ?? 0);
    if (d !== 0) return d < 0;
  }
  return x.length < y.length;
}

/** Source notes are in no listing and in no count of the folder index. */
const SOURCES = 'sources';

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
  const approvals: Entry[] = [];
  const paths = new Set<string>();
  const titles = new Map<string, string[]>();
  const stems = new Map<string, string[]>();
  function add(names: Map<string, string[]>, name: string, path: string) {
    const known = names.get(name);
    if (known) known.push(path);
    else names.set(name, [path]);
  }
  for (const { vault, path, title } of project.listed) {
    if (!inScope(scope, vault, path)) continue;
    paths.add(path);
    add(titles, title, path);
    add(stems, path.slice(path.lastIndexOf('/') + 1).replace(/\.md$/, ''), path);
  }

  // The server resolves a name over the whole vault, in this order: a path, a path
  // without `.md`, a title, a file name; then of the notes so named the first in path
  // order that holds the line. This reading has the names of the project's notes alone.
  // Of the rest it has a count for each top folder ('' is the vault's top), and that
  // only when the listing is whole.
  const whole = !project.gaps.some(
    (g) => g.kind === 'listing' || (g.kind === 'cut' && g.what === 'listing'),
  );
  const outside =
    whole && project.folders ? new Map(project.folders.map((f) => [f.path, f.notes])) : null;
  for (const path of paths) {
    const top = topFolder(path);
    outside?.set(top, (outside.get(top) ?? 0) - 1);
  }
  const mayHold = (top: string) => top === SOURCES || !outside || (outside.get(top) ?? 0) > 0;
  /** Whether the server means the project's note `path` by `name`, found in this `way`. */
  function verified(name: string, way: 'path' | 'short' | 'title' | 'file', path: string) {
    if (way === 'path') return true;
    // Every note's file ends in `.md`, and a note at the path as written comes first.
    if (way === 'short') return !name.endsWith('.md') || !mayHold(topFolder(name));
    // A title anywhere in the vault comes before a file name, and is not in the reading.
    if (way === 'file') return false;
    // A note outside the reading takes the name when it is at this path, or when it has
    // the title and the line and sorts before `path`.
    if (mayHold(topFolder(name))) return false;
    return [SOURCES, ...(outside?.keys() ?? [])].every(
      (top) => !mayHold(top) || (top !== '' && before(path, top + '/')),
    );
  }
  function named(name: string) {
    if (paths.has(name)) return { paths: [name], way: 'path' as const };
    if (paths.has(name + '.md')) return { paths: [name + '.md'], way: 'short' as const };
    const titled = titles.get(name);
    if (titled) return { paths: titled, way: 'title' as const };
    return { paths: stems.get(name) ?? [], way: 'file' as const };
  }
  function candidates(target: string) {
    const name = target.trim().replace(/^\.\//, '').replace(/^\//, '');
    const exact = named(name);
    const heading = name.indexOf('#');
    if (exact.paths.length || heading <= 0)
      return { paths: exact.paths, sure: (path: string) => verified(name, exact.way, path) };
    // The name is tried again without its heading only when no note of the vault has
    // the whole of it for a path, a title or a file name. Titles outside are not read.
    return { paths: named(name.slice(0, heading).trim()).paths, sure: () => false };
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
      const raw = loc.lines && note.text.get(loc.lines[0]);
      if (!loc.line_id || !raw || record.cut || loc.cut) {
        if (record.category === 'endorsed') incomplete = true;
        continue;
      }
      const entry = { note: note.path, title: note.title, line: loc.line_id, record, raw };
      index.set(key(note.path, loc.line_id), entry);
      if (record.category === 'endorsed') approvals.push(entry);
    }
  }

  // Pointer targets are vault-local. An id alone can also occur in a copy, and so can a
  // name: a pointer counts for a start only when the name is verified to mean its note.
  for (const approval of approvals) {
    const dismissed = startsDismissed(approval.raw);
    for (const p of approval.record.pointers) {
      if (p.type !== 'endorses') continue;
      const names = candidates(p.target);
      for (const path of names.paths) {
        const decision = index.get(key(path, p.line_id));
        const change = decision && starts.get(key(path, p.line_id));
        if (!change || (dismissed && plainDismissal(approval.raw, decision))) continue;
        // Whatever else starts with Dismissed may approve the start or set a finding
        // aside. Neither an approval nor a gap rests on it: a person has to say which.
        const result: Check =
          !p.resolved || p.cut || names.paths.length > 1 || !names.sure(path)
            ? { status: 'unknown', approval }
            : dismissed
              ? { status: 'confirm', approval, dismissed: true }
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
