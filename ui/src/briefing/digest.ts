// The briefing itself, worked out from what load.ts read: four groups of lines, the
// pins, and which of the groups could be incomplete. Pure functions, no React.
//
// | Group | Holds |
// |---|---|
// | change | `[decision]` and `[supersedes]` lines the window holds by write time or by effective date |
// | inference | the project's items of the review queue's unreviewed inferences |
// | question | `[question]` and `[contradiction]` lines nothing has replaced |
// | stale | lines whose code anchor drifted (the review queue), or that cite a source that is not there |
//
// A `[supersedes]` line is listed whatever it replaces: the line it replaces can be in a
// note outside the project, so the briefing cannot always tell that it was a decision, and
// a replaced fact is a change too. The item says what it replaces when that was read.

import type { ObsLine, Provenance, ReviewItem } from '../api/generated';
import { parseLine, standing, type DriftState, type Standing } from '../provenance';
import type { Gap, Loaded, LoadedNote } from './load';
import { GROUPS, seenKey, vaultMemory, type Group, type LineRef, type Memory } from './memory';
import { inFolder } from './scope';
import {
  appliesText,
  changeDay,
  changeKind,
  changeText,
  phaseOf,
  place,
  unplacedWhy,
  type ChangeKind,
  type Phase,
  type Window,
} from './time';

/** A line another line replaces, or disputes, as an item names it. */
export interface Other {
  note: string;
  line: string;
  category: string;
  words: string;
  /** When it applies, as words. */
  applies: string;
  /**
   * It applies today, or will. Under "Replaces" that means its replacement starts on a
   * later day.
   */
  still: boolean;
}

export interface Item {
  /** Unique in the briefing: the group and the line. */
  key: string;
  group: Group;
  vault: string;
  note: string;
  /** The line id. */
  line: string;
  /** The note's title. */
  title: string;
  /** What the line says, without the tokens the page shows as chips and dates. */
  words: string;
  category: string | undefined;
  provenance: Provenance;
  /** The line's record, when its note was read. */
  record: ObsLine | undefined;
  /** Whether it is current today, when its note was read. */
  standing: Standing | undefined;
  /** Written down in the window. */
  fresh: boolean;
  /** For a change: why the window holds it, and where the line is in its own life. */
  change?: { kind: ChangeKind; text: string; phase: Phase };
  /** For a line that cannot be placed in the window: why. */
  unplaced?: string;
  /** The lines this one replaces, where they were read. */
  replaces: Other[];
  /** It replaces a line that was not read, or that is no longer in its note. */
  replacesUnread: 'unread' | 'gone' | undefined;
  /** The lines that replace it, wherever they are: the server names them, read or not. */
  replacedBy: Array<{ vault: string; note: string; line: string }>;
  /** For a contradiction: the lines it disputes that were read. */
  disputes: Other[];
  /** For the review queue's items: the queue's reason. */
  reason: string | undefined;
  /**
   * For stale evidence: the worst drift among its anchors as the review queue reports
   * them, and the sources that are not there.
   */
  drift: DriftState | undefined;
  missingSources: string[];
}

export type PinState =
  /**
   * The line, as it is now: the item of the group that lists it, or, when no group does
   * (`grouped` false), the line by itself.
   */
  | { state: 'shown'; ref: LineRef; item: Item; grouped: boolean }
  /** Its note is not among the project's notes: removed, moved or out of reach. */
  | { state: 'gone'; ref: LineRef }
  /** Its note is there and was not read. */
  | { state: 'unread'; ref: LineRef }
  /** Its note was read and holds no line with this id any more. */
  | { state: 'changed'; ref: LineRef; title: string };

export interface Digest {
  window: Window;
  groups: Record<Group, Item[]>;
  pins: PinState[];
  /** Pins of this vault outside the project's folder. */
  pinsElsewhere: number;
  /** Decision and replacement lines whose write time cannot be placed in the window. */
  unplaced: Item[];
  /** Which groups may be missing items, because of a gap. */
  incomplete: Record<Group, boolean>;
  gaps: Gap[];
  /** Notes of the project: those listed, and those of them read to their end. */
  notes: { listed: number; read: number };
}

const lineKey = (note: string, line: string) => `${note}\n${line}`;

interface Indexed {
  note: LoadedNote;
  line: ObsLine;
  raw: string | undefined;
}

function wordsOf(raw: string | undefined): string {
  if (raw === undefined) return '';
  const parsed = parseLine(raw);
  return parsed.body || raw.trim();
}

function isEnded(line: Pick<ObsLine, 'valid'>, today: string): boolean {
  return phaseOf(line, today) === 'ended';
}

/**
 * The worst drift a review item names. The queue's reason for a drifted line is its
 * anchors, each as `<drift> <anchor>`, joined by `; ` (src/mcp/api/review.rs).
 */
const DRIFTS = ['gone', 'changed', 'unresolved'] as const;
export function driftOf(reason: string): DriftState | undefined {
  const named = new Set(reason.split('; ').map((part) => part.split(' ', 1)[0]));
  return DRIFTS.find((drift) => named.has(drift));
}

function isReplaced(line: Pick<ObsLine, 'superseded_by'>): boolean {
  return (line.superseded_by?.length ?? 0) > 0;
}

/** Which groups a gap can leave short. */
function shortens(gap: Gap): Group[] {
  switch (gap.kind) {
    case 'listing':
      return ['change', 'question', 'stale'];
    case 'unread':
      // Missing sources are looked for in every note; decisions only in the watched ones.
      return gap.watched > 0 ? ['change', 'question', 'stale'] : ['stale'];
    case 'note':
      return ['change', 'question', 'stale'];
    case 'queue':
      return [gap.queue === 'drift' ? 'stale' : 'inference'];
    case 'cut':
      return gap.what === 'inference' || gap.what === 'drift'
        ? [gap.what === 'drift' ? 'stale' : 'inference']
        : ['change', 'question', 'stale'];
  }
}

export function buildDigest(loaded: Loaded, window: Window, memory: Memory): Digest {
  const { scope } = loaded;
  const index = new Map<string, Indexed>();
  for (const note of loaded.notes) {
    for (const line of note.lines) {
      const id = line.loc.line_id;
      const number = line.loc.lines?.[0];
      if (id === undefined) continue;
      // Identical lines of one note share an id (contract 4.4): the first stands for them.
      const key = lineKey(note.path, id);
      if (!index.has(key)) {
        index.set(key, {
          note,
          line,
          raw: number === undefined ? undefined : note.text.get(number),
        });
      }
    }
  }
  const startOf = (loc: { vault: string; note: string; line_id?: string | undefined }) =>
    loc.vault === scope.vault && loc.line_id !== undefined
      ? index.get(lineKey(loc.note, loc.line_id))?.line.valid?.from
      : undefined;

  /**
   * Where a line is in its own life today, as the sentence on its card says it (the
   * Inspector's `standing`), so that a badge never says otherwise than that sentence.
   * `standing` knows what `valid.to` alone does not: the server keeps a line's own end
   * (`@effective[from, to)`) when a replacement starts before it, and a replacement with
   * no date has no start to compare, yet replaces the line all the same.
   */
  const phases = new Map<Indexed, Phase>();
  const phaseNow = (entry: Indexed): Phase => {
    const known = phases.get(entry);
    if (known) return known;
    const { state } = standing(entry.line, window.today, { raw: entry.raw, startOf });
    const phase =
      state === 'replaced' || state === 'ended'
        ? 'ended'
        : state === 'later'
          ? 'scheduled'
          : 'current';
    phases.set(entry, phase);
    return phase;
  };

  /** Whether a line that replaces `line` is outside what was read. */
  const replacedUnread = (line: ObsLine) =>
    (line.superseded_by ?? []).some(
      (by) =>
        by.vault !== scope.vault ||
        by.line_id === undefined ||
        !index.has(lineKey(by.note, by.line_id)),
    );

  /**
   * The line with its range ending on the day it stopped applying, as far as anything
   * read tells: its own end or the start of a replacement that was read, whichever came
   * first. A line ended by a replacement with no known start has no end day here: the
   * replacement gives no date, or it was not read, and then the line may still apply.
   */
  const timed = (entry: Indexed): ObsLine => {
    const { line } = entry;
    if (!line.valid || phaseNow(entry) !== 'ended') return line;
    const { from, to } = line.valid;
    const [end] = [to, ...(line.superseded_by ?? []).map((by) => startOf(by))]
      .flatMap((day) => (day !== undefined && day <= window.today ? [day] : []))
      .sort();
    return { ...line, valid: end === undefined ? { from } : { from, to: end } };
  };

  /** A line as another line's card names it: what it says, and when it applies. */
  const other = (entry: Indexed): Other => ({
    note: entry.note.path,
    line: entry.line.loc.line_id ?? '',
    category: entry.line.category,
    words: wordsOf(entry.raw),
    applies: appliesText(timed(entry)),
    still: phaseNow(entry) !== 'ended',
  });

  // What each line replaces, among the lines read: the other end of `superseded_by`.
  const replacedBy = new Map<string, Indexed[]>();
  for (const entry of index.values()) {
    for (const by of entry.line.superseded_by ?? []) {
      if (by.vault !== scope.vault || by.line_id === undefined) continue;
      const key = lineKey(by.note, by.line_id);
      replacedBy.set(key, [...(replacedBy.get(key) ?? []), entry]);
    }
  }

  /** Whether a line is a change of this window: a decision one of whose dates is in it. */
  const isChange = (entry: Indexed) =>
    (entry.line.category === 'decision' || entry.line.category === 'supersedes') &&
    changeKind(timed(entry), window, phaseNow(entry)) !== undefined;

  const itemOf = (group: Group, entry: Indexed): Item => {
    const { note, line, raw } = entry;
    const id = line.loc.line_id ?? '';
    const replaced = replacedBy.get(lineKey(note.path, id)) ?? [];
    // And what those replaced in their turn, where they are changes of this window that
    // no longer apply: among the changes such a line is not listed (its replacement is),
    // so what its own card would have named is named here. On a card of another group
    // this can repeat what that line's own card says. The walk stops at a line that is
    // old news, so a limit replaced every month does not bring a year of them along, and
    // at one that applies today or will, which has its own card.
    const keyOf = (e: Indexed) => lineKey(e.note.path, e.line.loc.line_id ?? '');
    const chain = [...replaced];
    const met = new Set([lineKey(note.path, id), ...chain.map(keyOf)]);
    for (let at = 0; at < chain.length; at += 1) {
      const earlier = chain[at];
      if (!earlier || !isChange(earlier) || phaseNow(earlier) !== 'ended') continue;
      for (const before of replacedBy.get(keyOf(earlier)) ?? []) {
        if (met.has(keyOf(before))) continue;
        met.add(keyOf(before));
        chain.push(before);
      }
    }
    const pointsAt = line.pointers.filter((p) => p.type === 'supersedes');
    const disputed = line.pointers
      .filter((p) => p.type === 'contradicts')
      .flatMap((p) =>
        loaded.notes
          .filter((n) => n.title === p.target)
          .flatMap((n) => index.get(lineKey(n.path, p.line_id)) ?? []),
      );
    return {
      key: `${group}\n${lineKey(note.path, id)}`,
      group,
      vault: note.vault,
      note: note.path,
      line: id,
      title: note.title,
      words: wordsOf(raw),
      category: line.category,
      provenance: line.provenance,
      record: line,
      standing: standing(line, window.today, { raw, startOf }),
      fresh: place(line.written, window) === 'within',
      replaces: chain.map(other),
      replacesUnread:
        pointsAt.length > replaced.length
          ? pointsAt.some((p) => !p.resolved)
            ? 'gone'
            : 'unread'
          : undefined,
      replacedBy: (line.superseded_by ?? []).flatMap((by) =>
        by.line_id === undefined ? [] : [{ vault: by.vault, note: by.note, line: by.line_id }],
      ),
      disputes: disputed.map(other),
      reason: undefined,
      drift: undefined,
      missingSources: line.sources.filter((s) => !s.resolved).map((s) => s.target),
    };
  };

  /** An item of the review queue: its line's record too, when its note was read. */
  const queued = (group: Group, queue: ReviewItem): Item => {
    const entry = index.get(lineKey(queue.note, queue.line_id));
    const parsed = parseLine(queue.text);
    const base: Item = entry
      ? itemOf(group, entry)
      : {
          key: `${group}\n${lineKey(queue.note, queue.line_id)}`,
          group,
          vault: queue.vault,
          note: queue.note,
          line: queue.line_id,
          title: loaded.listed.find((n) => n.path === queue.note)?.title ?? '',
          words: parsed.body || queue.text.trim(),
          category: parsed.category,
          provenance: queue.provenance,
          record: undefined,
          standing: undefined,
          fresh: false,
          replaces: [],
          replacesUnread: undefined,
          replacedBy: [],
          disputes: [],
          reason: undefined,
          drift: undefined,
          missingSources: [],
        };
    return { ...base, reason: queue.reason };
  };

  const byNote = (a: Item, b: Item) =>
    (a.note < b.note ? -1 : a.note > b.note ? 1 : 0) ||
    (a.record?.loc.lines?.[0] ?? 0) - (b.record?.loc.lines?.[0] ?? 0) ||
    (a.line < b.line ? -1 : a.line > b.line ? 1 : 0);
  const freshFirst = (a: Item, b: Item) => Number(b.fresh) - Number(a.fresh) || byNote(a, b);

  // ---- changes ----
  const candidates = new Map<string, Item>();
  const cannotPlace: Item[] = [];
  for (const entry of index.values()) {
    const { line } = entry;
    if (line.category !== 'decision' && line.category !== 'supersedes') continue;
    const at = timed(entry);
    const phase = phaseNow(entry);
    const kind = changeKind(at, window, phase);
    const item = itemOf('change', entry);
    const why = unplacedWhy(at, window);
    if (kind) {
      candidates.set(lineKey(item.note, item.line), {
        ...item,
        change: {
          kind,
          text: changeText(kind, at, window, replacedUnread(line)),
          phase,
        },
      });
    } else if (why !== undefined) {
      cannotPlace.push({ ...item, unplaced: why });
    }
  }
  // A line whose replacement is a change too is told there, as what it replaces: directly,
  // or through the lines between them, which are dropped for the same reason. One whose
  // replacement is not among the changes (it is in another folder or vault, in a note not
  // read, or old news itself) stays, as "replaced": the project lost a decision, and
  // nothing else here would say so. So does one that applies today or will: its own card
  // says what it is and links to the line that will replace it.
  const changes = [...candidates.values()].filter(
    (item) =>
      item.change?.phase !== 'ended' ||
      !(item.record?.superseded_by ?? []).some(
        (by) =>
          by.vault === scope.vault &&
          by.line_id !== undefined &&
          candidates.has(lineKey(by.note, by.line_id)),
      ),
  );
  const dayOf = (item: Item) => {
    const entry = index.get(lineKey(item.note, item.line));
    return entry ? changeDay(timed(entry), window) : '';
  };
  // Newest first, by the latest day of the item that falls in the window.
  changes.sort((a, b) => {
    const [x, y] = [dayOf(a), dayOf(b)];
    return (x === y ? 0 : x > y ? -1 : 1) || byNote(a, b);
  });

  // ---- open questions and disputes ----
  const questions: Item[] = [];
  for (const entry of index.values()) {
    const { line } = entry;
    if (line.category !== 'question' && line.category !== 'contradiction') continue;
    if (isReplaced(line) || isEnded(line, window.today)) continue;
    const item = itemOf('question', entry);
    if (line.category === 'contradiction') {
      // Settled once every line it disputes was replaced. One that was not read counts as
      // open: nothing shows that it was settled.
      const targets = line.pointers.filter((p) => p.type === 'contradicts');
      const settled =
        targets.length > 0 &&
        targets.every((p) =>
          loaded.notes
            .filter((n) => n.title === p.target)
            .some((n) => {
              const target = index.get(lineKey(n.path, p.line_id));
              return target !== undefined && isReplaced(target.line);
            }),
        );
      if (settled) continue;
    }
    questions.push(item);
  }
  questions.sort(freshFirst);

  // ---- stale evidence ----
  const stale = new Map<string, Item>();
  for (const queue of loaded.review.drift) {
    const item = queued('stale', queue);
    // Identical lines of a note share an id: the first of the queue stands for them.
    if (!stale.has(item.key)) stale.set(item.key, { ...item, drift: driftOf(queue.reason) });
  }
  for (const entry of index.values()) {
    const { line } = entry;
    if (!line.sources.some((s) => !s.resolved)) continue;
    if (isReplaced(line) || isEnded(line, window.today)) continue;
    const item = itemOf('stale', entry);
    const listed = stale.get(item.key);
    stale.set(item.key, listed ? { ...listed, missingSources: item.missingSources } : item);
  }

  const inferences = new Map<string, Item>();
  for (const queue of loaded.review.inference) {
    const item = queued('inference', queue);
    if (!inferences.has(item.key)) inferences.set(item.key, item);
  }

  const groups: Record<Group, Item[]> = {
    change: changes,
    inference: [...inferences.values()].sort(freshFirst),
    question: questions,
    stale: [...stale.values()].sort(byNote),
  };

  // ---- pins ----
  const kept = vaultMemory(memory, scope.vault).pins;
  const listedPaths = new Set(loaded.listed.map((n) => n.path));
  const readNotes = new Map(loaded.notes.map((n) => [n.path, n]));
  // A note read in part, and a list of notes that stopped early, prove nothing about a
  // line or a note that is missing from them.
  const partly = new Set(
    loaded.gaps.flatMap((gap) =>
      gap.kind === 'note' || (gap.kind === 'cut' && gap.what === 'note') ? [gap.note ?? ''] : [],
    ),
  );
  const listingShort = loaded.gaps.some(
    (gap) => gap.kind === 'listing' || (gap.kind === 'cut' && gap.what === 'listing'),
  );
  const pins = kept
    .filter((pin) => inFolder(pin.note, scope.folder))
    .map<PinState>((ref) => {
      // A pin shows what the briefing says of its line, where a group lists it.
      const listed = GROUPS.flatMap((g) => groups[g]).find(
        (item) => item.note === ref.note && item.line === ref.line,
      );
      if (listed) return { state: 'shown', ref, item: listed, grouped: true };
      const entry = index.get(lineKey(ref.note, ref.line));
      if (entry) return { state: 'shown', ref, item: itemOf('change', entry), grouped: false };
      const read = readNotes.get(ref.note);
      if (read && !partly.has(ref.note)) return { state: 'changed', ref, title: read.title };
      const maybe = read !== undefined || listedPaths.has(ref.note) || listingShort;
      return { state: maybe ? 'unread' : 'gone', ref };
    });

  const incomplete = Object.fromEntries(GROUPS.map((g) => [g, false])) as Record<Group, boolean>;
  for (const gap of loaded.gaps) for (const group of shortens(gap)) incomplete[group] = true;

  return {
    window,
    groups,
    pins,
    pinsElsewhere: kept.length - pins.length,
    unplaced: cannotPlace.sort(byNote),
    incomplete,
    gaps: loaded.gaps,
    notes: {
      listed: loaded.listed.length,
      read: loaded.notes.filter((n) => !partly.has(n.path)).length,
    },
  };
}

/**
 * What a seen mark on an item is kept under: its group, and for a change also where the
 * line was in its own life (`Phase`, as `phaseNow` decides it). A line seen while it "starts later"
 * comes back as news on the day it takes effect, and again if it ends. The window does
 * not enter into it: a line seen as new is still seen the next day, when the same line
 * is "added late" to a window that starts later.
 */
export function markOf(item: Pick<Item, 'group' | 'change'>): string {
  return item.change ? `${item.group}:${item.change.phase}` : item.group;
}

/** Whether a person marked an item as seen. */
export function isSeen(
  memory: Memory,
  item: Pick<Item, 'group' | 'change' | 'vault' | 'note' | 'line'>,
): boolean {
  return vaultMemory(memory, item.vault).seen.includes(seenKey(markOf(item), item));
}

/** Whether a line is pinned. */
export function isPinned(memory: Memory, item: Pick<Item, 'vault' | 'note' | 'line'>): boolean {
  return vaultMemory(memory, item.vault).pins.some(
    (pin) => pin.note === item.note && pin.line === item.line,
  );
}
