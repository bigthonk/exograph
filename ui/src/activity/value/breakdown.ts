// Reuse across sessions, and the downstream lines it shows in: one rule for the count and
// for the breakdown beside it. A line is its first writer's, and each write that can be the
// first is judged by itself, from its own evidence. Every question has three answers. A
// count needs every candidate to say yes, a definite miss needs every candidate to say no,
// and whatever is left is listed as unresolved, with the reason. Lines are keyed by their
// visible identity (vault, note, line_id), never by their wording.

import {
  citeLine,
  firstWrites,
  isCut,
  isNote,
  isWithin,
  leaves,
  noteKey,
  placeKey,
  precedesWrite,
  type Answer,
  type Edges,
  type Line,
  type Lines,
  type Window,
  type Writing,
} from './records';
import type {
  Cited,
  DownstreamBreakdown,
  DownstreamCitation,
  DownstreamGroup,
  Item,
  Miss,
  NoteRef,
  PlaceRef,
  UnresolvedReason,
  ValueInput,
} from './types';

const SEP = '\u0000';

type Edge = { name: string; to: PlaceRef };

/** Whether something holds of one write, or of every candidate write of a line. */
type Verdict =
  | { is: 'yes'; sources: readonly Line[] }
  | { is: 'no' }
  | { is: 'open'; why: UnresolvedReason; sources: readonly Line[] };

const NO: Verdict = { is: 'no' };

function open(why: UnresolvedReason, sources: readonly Line[] = []): Verdict {
  return { is: 'open', why, sources };
}

function anyOf(answers: readonly Answer[]): Answer {
  return answers.includes('yes') ? 'yes' : answers.includes('unsure') ? 'unsure' : 'no';
}

/**
 * What every candidate says. They may each be the one that counts, so a yes needs every
 * one of them to say yes, and a no every one to say no. `tied` is the reason when they
 * are each sure and do not agree.
 */
function all(verdicts: readonly Verdict[], tied: UnresolvedReason = 'time-unknown'): Verdict {
  if (verdicts.every((v) => v.is === 'no')) return NO;
  const sources = [...new Set(verdicts.flatMap((v) => (v.is === 'no' ? [] : v.sources)))];
  if (verdicts.every((v) => v.is === 'yes')) return { is: 'yes', sources };
  const unsettled = verdicts.find((v) => v.is === 'open');
  return open(unsettled?.is === 'open' ? unsettled.why : tied, sources);
}

function edgeKey(edge: Edge): string {
  return `${edge.name}${SEP}${placeKey(edge.to)}`;
}

function noteOf({ vault, note }: NoteRef): NoteRef {
  return { vault, note };
}

/**
 * The writes that can be the first writing of a line. A write that the log lists and
 * `read` did not return may have been undone since, so the first is taken twice, with
 * those writes and without them, and both answers are candidates.
 */
function candidatesOf(lines: Lines, place: PlaceRef): Writing[] {
  const writings = lines.writingsOf(place);
  const found = new Map<string, Writing>();
  for (const world of [writings, writings.filter((w) => w.line)]) {
    // Whichever was the first had been written by the time the earliest of them had.
    const by = Math.min(...world.map((w) => w.when.to));
    for (const w of firstWrites(world)) {
      const to = Math.max(w.when.from, Math.min(w.when.to, by));
      const candidate = to === w.when.to ? w : { ...w, when: { from: w.when.from, to } };
      found.set(`${String(writings.indexOf(w))}${SEP}${String(to)}`, candidate);
    }
  }
  return [...found.values()];
}

/** The time of a writing: of its write when the log gives it, else the day of its stamp. */
function timeOfWriting(w: Writing): string | undefined {
  if (w.line && !w.line.exact) return w.line.obs.written;
  return Number.isFinite(w.when.from) ? new Date(w.when.from).toISOString() : undefined;
}

/** The write and time of a line are given only when one write alone can be its first. */
function onlyWrite(candidates: readonly Writing[]): { write_id?: string; t?: string } {
  const [only, ...rest] = candidates;
  if (!only || rest.some((w) => w.write_id !== only.write_id || w.line !== only.line)) return {};
  const t = timeOfWriting(only);
  return {
    ...(only.write_id === undefined ? {} : { write_id: only.write_id }),
    ...(t === undefined ? {} : { t }),
  };
}

interface Rule {
  input: ValueInput;
  window: Window;
  can: (vault: string | undefined) => boolean;
  lines: Lines;
  edges: Edges;
}

/** Whether what an edge names was another session's work before `c` was written. */
function foreign(rule: Rule, c: Writing, to: PlaceRef): Verdict {
  const { lines } = rule;
  if (to.line_id !== undefined) {
    const sources = candidatesOf(lines, to);
    if (sources.length === 0) return open('line-missing');
    return all(
      sources.map((s): Verdict => {
        const cut = !s.line || isCut(s.line.obs);
        if (
          s.session === undefined
            ? !cut && s.line?.obs.author.kind === 'human'
            : s.session === c.session
        )
          return NO;
        const order = precedesWrite(s, c);
        if (order === 'no') return NO;
        if (!s.line || cut) return open('line-missing');
        if (s.session === undefined) return open('session-unknown');
        return order === 'yes' ? { is: 'yes', sources: [s.line] } : open('time-unknown', [s.line]);
      }),
    );
  }
  // The whole note: a use of another session's work only while this session had not
  // written to the note itself.
  const rows = lines
    .inNote(to)
    .filter((r) => r.write_id !== c.write_id && r.line?.key !== placeKey(c.place));
  const own = anyOf(rows.filter((r) => r.session === c.session).map((r) => precedesWrite(r, c)));
  if (own === 'yes') return NO;
  const others = rows
    .filter((r) => r.read && r.session !== c.session && !r.byHand)
    .map((r) => ({ r, order: precedesWrite(r, c) }))
    .filter(({ order }) => order !== 'no');
  if (others.length === 0) return NO;
  const sure = others.filter(
    ({ r, order }) => order === 'yes' && r.session !== undefined && !r.cut,
  );
  const sources = (sure.length > 0 ? sure : others).flatMap(({ r }) =>
    r.line && !r.cut ? [r.line] : [],
  );
  if (own === 'unsure') return open('time-unknown', sources);
  if (others.some(({ r }) => r.session === undefined)) return open('session-unknown', sources);
  if (sure.length > 0) return { is: 'yes', sources };
  return others.some(({ r }) => !r.cut) ? open('time-unknown', sources) : open('line-missing');
}

/** One line identity with the writes that can be its first and the edges out of it. */
interface Destination {
  place: Required<PlaceRef>;
  key: string;
  candidates: readonly Writing[];
  /** Whether `read` returned any writing of the line. */
  wasRead: boolean;
  /** The distinct relation edges out of the line id that cite something. */
  named: readonly Edge[];
  /** Whether a candidate was served a note, or names by an edge: by its own edges alone. */
  shows: (c: Writing, edge: Edge | string) => Answer;
}

function destinationOf(rule: Rule, place: Required<PlaceRef>): Destination {
  const { lines, edges } = rule;
  const out = edges.out(place);
  const named = new Map<string, Edge>();
  for (const { relation } of out) {
    if (relation && relation.name !== 'src') named.set(edgeKey(relation), relation);
  }
  const candidates = candidatesOf(lines, place);
  return {
    place,
    key: placeKey(place),
    // A line that was linked and is on no record still has a writer, of whom nothing is known.
    candidates:
      candidates.length > 0 ? candidates : [{ place, when: { from: -Infinity, to: Infinity } }],
    wasRead: lines.writingsOf(place).some((w) => w.line),
    named: [...named.values()],
    shows: (c, edge) =>
      anyOf(
        out
          .filter((o) =>
            typeof edge === 'string'
              ? o.served === edge
              : o.relation !== undefined && edgeKey(o.relation) === edgeKey(edge),
          )
          .map((o) => leaves(o.from, c)),
      ),
  };
}

/** In a snapshot of the write log, only the writes it selected are destinations. */
function selected(rule: Rule, dest: Destination, c: Writing): boolean {
  const refs = rule.input.destinationWrites;
  return !refs || refs.some((r) => r.write_id === c.write_id && placeKey(r) === dest.key);
}

/**
 * Whether one candidate write cites what `edge` names, as another session's earlier work
 * it had been served. `served: false` leaves the serving out, to ask what the naming alone
 * would be.
 */
function cites(rule: Rule, dest: Destination, c: Writing, edge: Edge, served = true): Verdict {
  const inside = isWithin(c.when, rule.window);
  const shown = [dest.shows(c, edge), ...(served ? [dest.shows(c, noteKey(edge.to))] : [])];
  if (!selected(rule, dest, c) || inside === 'no' || shown.includes('no')) return NO;
  if (c.session === undefined) {
    const cut = c.line !== undefined && isCut(c.line.obs);
    return open(cut ? 'cut-destination' : c.line ? 'session-unknown' : 'missing-line');
  }
  const source = foreign(rule, c, edge.to);
  if (source.is !== 'yes') return source;
  if (inside === 'unsure') return open('time-unknown', source.sources);
  if (!c.line) return open(dest.wasRead ? 'missing-write' : 'missing-line', source.sources);
  return shown.includes('unsure') ? open('evidence-unplaced', source.sources) : source;
}

function citesForAll(rule: Rule, dest: Destination, edge: Edge, served = true): Verdict {
  const unread = dest.candidates.some((c) => !c.line);
  return all(
    dest.candidates.map((c) => cites(rule, dest, c, edge, served)),
    unread ? (dest.wasRead ? 'missing-write' : 'missing-line') : 'time-unknown',
  );
}

function replacedBy(rule: Rule, writings: readonly Writing[]): boolean {
  return writings.some((w) => w.line?.obs.superseded_by?.some((by) => rule.can(by.vault)));
}

/** The citation of a source. With several possible first writes of it, none is named. */
function citationOf(rule: Rule, edge: Edge): DownstreamCitation {
  const firsts = edge.to.line_id === undefined ? [] : candidatesOf(rule.lines, edge.to);
  return {
    relation: edge.name,
    target: edge.to,
    ...(replacedBy(rule, firsts) ? { replaced: true } : {}),
    ...onlyWrite(firsts),
  };
}

const MISS: Partial<Record<UnresolvedReason, Miss>> = {
  'time-unknown': 'time-unknown',
  'session-unknown': 'session-unknown',
  'evidence-unplaced': 'evidence-unplaced',
};

type Bucket = Map<string, DownstreamGroup & { citations: DownstreamCitation[] }>;

function add(
  bucket: Bucket,
  group: Omit<DownstreamGroup, 'citations'>,
  citation: DownstreamCitation,
) {
  const known = bucket.get(group.key) ?? { ...group, citations: [] };
  bucket.set(group.key, known);
  const reason = citation.unresolvedReason;
  if (reason && !known.unresolvedReasons?.includes(reason)) {
    known.unresolvedReasons = [...(known.unresolvedReasons ?? []), reason];
  }
  const same = (c: DownstreamCitation) =>
    c.relation === citation.relation && placeKey(c.target) === placeKey(citation.target);
  if (!known.citations.some(same)) known.citations.push(citation);
}

export interface Reuse {
  breakdown: DownstreamBreakdown;
  /** What each line says of each note: counted, missed, or in neither number. */
  items: ReadonlyArray<{ list: 'counted' | 'missed' | 'undecided' | 'aside'; item: Item }>;
}

/**
 * Notes that a new line names, of the notes its writer had been served, where another
 * session had written the note before; and the lines that do so, grouped by what they
 * are. Only vaults in `input.readable` are looked at.
 */
export function reuseOf(rule: Rule): Reuse {
  const { lines, edges, window } = rule;
  const decisions: Bucket = new Map();
  const nonDecisions: Bucket = new Map();
  const unclassified: Bucket = new Map();
  const unresolved: Bucket = new Map();
  const items: Array<Reuse['items'][number]> = [];

  const judge = (place: Required<PlaceRef>) => {
    if (edges.out(place).length === 0) return;
    const dest = destinationOf(rule, place);
    const { candidates } = dest;
    const read = candidates.filter((c) => c.line);
    const cut = read.some((c) => c.line && isCut(c.line.obs));
    // One category, the same in every writing that was read, and not blank.
    const categories = new Set(read.map((c) => c.line?.obs.category));
    const [only] = categories.size === 1 && !cut ? [...categories] : [];
    const category = only?.trim() ? only : undefined;
    const group = {
      key: dest.key,
      place,
      ...(replacedBy(rule, candidates) ? { replaced: true } : {}),
      ...onlyWrite(candidates),
    };
    const verdicts = dest.named.map((edge) => {
      const verdict = citesForAll(rule, dest, edge);
      if (verdict.is === 'open') {
        add(
          unresolved,
          { ...group, ...(category ? { category } : {}) },
          { ...citationOf(rule, edge), unresolvedReason: verdict.why },
        );
      } else if (verdict.is === 'yes') {
        const citation = citationOf(rule, edge);
        if (cut) add(unclassified, { ...group, unclassifiedReason: 'cut-destination' }, citation);
        else if (!category)
          add(unclassified, { ...group, unclassifiedReason: 'missing-category' }, citation);
        else
          add(category === 'decision' ? decisions : nonDecisions, { ...group, category }, citation);
      }
      return { edge, verdict };
    });

    // The notes: each is counted, missed or left open by this line.
    const about = new Map<string, NoteRef>();
    for (const o of edges.out(place)) {
      if (o.served !== undefined) {
        const [vault = '', note = ''] = o.served.split(SEP);
        about.set(o.served, { vault, note });
      }
    }
    for (const { to } of dest.named) about.set(noteKey(to), noteOf(to));
    const writes = (role: 'used-in' | 'served'): Cited[] =>
      candidates.map((c) => {
        const t = timeOfWriting(c);
        return c.line
          ? citeLine(role, c.line)
          : {
              kind: 'place',
              role,
              ...place,
              ...(t === undefined ? {} : { t }),
              ...(c.write_id === undefined ? {} : { write_id: c.write_id }),
            };
      });
    for (const [key, note] of about) {
      const to = dest.named.filter((edge) => noteKey(edge.to) === key);
      // One citation that holds is enough to count the note, and one that may hold outweighs none.
      const settled = (list: readonly Verdict[]) => {
        const yes = list.flatMap((v) => (v.is === 'yes' ? [v] : []));
        const said = yes.length > 0 ? yes : list.flatMap((v) => (v.is === 'open' ? [v] : []));
        const [first] = said;
        const sources = [...new Set(said.flatMap((v) => v.sources))];
        return first && { is: first.is, why: first.is === 'open' ? first.why : undefined, sources };
      };
      const used = settled(verdicts.filter(({ edge }) => to.includes(edge)).map((v) => v.verdict));
      const item = (role: 'used-in' | 'served', sources: readonly Line[], miss?: Miss): Item => ({
        key,
        place: note,
        ...(miss ? { miss } : {}),
        cited: [...sources.map((l) => citeLine('memory', l)), ...writes(role)],
      });
      if (used?.is === 'yes') {
        items.push({ list: 'counted', item: item('used-in', used.sources) });
        continue;
      }
      if (used) {
        const miss = (used.why && MISS[used.why]) ?? 'line-missing';
        items.push({ list: 'undecided', item: item('used-in', used.sources, miss) });
        continue;
      }
      // No citation of the note. Each candidate says by itself whether the note is a miss:
      // served to it, and another session's before it wrote.
      const each = candidates.map((c) => {
        const inside = isWithin(c.when, window);
        const before =
          c.session === undefined
            ? 'no'
            : anyOf(
                lines
                  .inNote(note)
                  .filter((r) => r.read && r.session !== undefined && r.session !== c.session)
                  .filter((r) => r.line?.key !== dest.key)
                  .map((r) => {
                    const order = precedesWrite(r, c);
                    return r.cut && order === 'yes' ? 'unsure' : order;
                  }),
              );
        const answers = [
          selected(rule, dest, c) ? 'yes' : 'no',
          inside,
          dest.shows(c, key),
          before,
        ];
        return answers.includes('no') ? 'no' : answers.includes('unsure') ? 'unsure' : 'yes';
      });
      if (each.every((a) => a === 'yes')) {
        items.push({ list: 'missed', item: item('served', [], 'not-named') });
      } else if (candidates.every((c) => dest.shows(c, key) === 'no')) {
        // Named and not served: whether it belongs to the denominator is not on record.
        const naming = settled(to.map((edge) => citesForAll(rule, dest, edge, false)));
        if (naming)
          items.push({ list: 'aside', item: item('used-in', naming.sources, 'not-served') });
      } else if (each.some((a) => a !== 'no')) {
        const miss: Miss = candidates.some((c) => !c.line)
          ? 'line-missing'
          : candidates.some((c) => dest.shows(c, key) === 'unsure')
            ? 'evidence-unplaced'
            : 'time-unknown';
        items.push({ list: 'aside', item: item('served', [], miss) });
      }
    }
  };

  const seen = new Set<string>();
  for (const line of lines.all) {
    seen.add(line.key);
    judge(line.place);
  }
  if (rule.input.links.state === 'read') {
    // Lines that were linked and not read, in the order of the links.
    for (const { from } of rule.input.links.records) {
      if (!isNote(from) || from.line_id === undefined || !rule.can(from.vault)) continue;
      const place = { vault: from.vault, note: from.note, line_id: from.line_id };
      if (seen.has(placeKey(place))) continue;
      seen.add(placeKey(place));
      judge(place);
    }
  }
  // An edge out of a note that names no line of it has no writer to ask.
  for (const { from, name, to } of edges.unplaced) {
    if (name === 'src') continue;
    add(
      unresolved,
      { key: `${noteKey(from)}${SEP}missing-identity`, place: from },
      { ...citationOf(rule, { name, to }), unresolvedReason: 'missing-identity' },
    );
  }

  const count = (bucket: Bucket) =>
    [...bucket.values()].reduce((n, g) => n + g.citations.length, 0);
  return {
    items,
    breakdown: {
      citations: count(decisions) + count(nonDecisions) + count(unclassified),
      decisions: [...decisions.values()],
      decisionCitations: count(decisions),
      nonDecisions: [...nonDecisions.values()],
      nonDecisionCitations: count(nonDecisions),
      unclassified: [...unclassified.values()],
      unclassifiedCitations: count(unclassified),
      unresolved: [...unresolved.values()],
    },
  };
}
