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
  Role,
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
const YES: Verdict = { is: 'yes', sources: [] };

/** Of several reasons the one that is given, whatever order the records came in. */
const REASONS: readonly UnresolvedReason[] = [
  'missing-identity',
  'missing-line',
  'missing-write',
  'cut-destination',
  'line-missing',
  'session-unknown',
  'evidence-unplaced',
  'time-unknown',
];
const MISSES: readonly Miss[] = [
  'line-missing',
  'session-unknown',
  'evidence-unplaced',
  'time-unknown',
  'not-served',
  'not-named',
];

function whyOf(verdicts: readonly Verdict[]): UnresolvedReason | undefined {
  const reasons = verdicts.flatMap((v) => (v.is === 'open' ? [v.why] : []));
  return REASONS.find((reason) => reasons.includes(reason));
}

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
  return open(whyOf(verdicts) ?? tied, sources);
}

/** One that holds is enough, and one that may hold outweighs none. */
function any(verdicts: readonly Verdict[]): Verdict {
  const yes = verdicts.filter((v) => v.is === 'yes');
  const said = yes.length > 0 ? yes : verdicts.filter((v) => v.is === 'open');
  const sources = [...new Set(said.flatMap((v) => v.sources))];
  if (yes.length > 0) return { is: 'yes', sources };
  const why = whyOf(said);
  return why ? open(why, sources) : NO;
}

function edgeKey(edge: Edge): string {
  return `${edge.name}${SEP}${placeKey(edge.to)}`;
}

function noteOf({ vault, note }: NoteRef): NoteRef {
  return { vault, note };
}

/**
 * The writes that can be the first writing of a line. A write that the log lists and `read`
 * did not return may have been undone since, each by itself. So a write is a candidate
 * unless a writing that was read is known to precede it, and among the writings that were
 * read, the first ones.
 */
function candidatesOf(lines: Lines, place: PlaceRef): Writing[] {
  const writings = lines.writingsOf(place);
  const read = writings.filter((w) => w.line);
  const unread = writings.filter(
    (w) => !w.line && !read.some((r) => precedesWrite(r, w) === 'yes'),
  );
  // Whichever was the first had been written by the time the earliest that was read had.
  const by = Math.min(...read.map((w) => w.when.to));
  return [...firstWrites(read), ...unread].map((w) => {
    const to = Math.max(w.when.from, Math.min(w.when.to, by));
    return to === w.when.to ? w : { ...w, when: { from: w.when.from, to } };
  });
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
  // A write of another session that `read` did not return was made, and confirms nothing.
  const others = rows
    .filter((r) => r.session !== c.session && !r.byHand)
    .map((r) => ({ r, order: precedesWrite(r, c) }))
    .filter(({ order }) => order !== 'no');
  if (others.length === 0) return NO;
  const sure = others.filter(
    ({ r, order }) => order === 'yes' && r.read && r.session !== undefined && !r.cut,
  );
  const sources = (sure.length > 0 ? sure : others).flatMap(({ r }) =>
    r.line && !r.cut ? [r.line] : [],
  );
  if (own === 'unsure') return open('time-unknown', sources);
  if (others.some(({ r }) => r.session === undefined)) return open('session-unknown', sources);
  if (sure.length > 0) return { is: 'yes', sources };
  return others.some(({ r }) => r.read && !r.cut)
    ? open('time-unknown', sources)
    : open('line-missing');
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
  if (c.session === undefined) return unknownWriter(c);
  const source = foreign(rule, c, edge.to);
  if (source.is !== 'yes') return source;
  if (inside === 'unsure') return open('time-unknown', source.sources);
  if (!c.line) return open(unreadOf(dest), source.sources);
  return shown.includes('unsure') ? open('evidence-unplaced', source.sources) : source;
}

/** A writing with no session has none to compare with another's. */
function unknownWriter(c: Writing): Verdict {
  const cut = c.line !== undefined && isCut(c.line.obs);
  return open(cut ? 'cut-destination' : c.line ? 'session-unknown' : 'missing-line');
}

/** Why a candidate that was not read settles nothing. */
function unreadOf(dest: Destination): UnresolvedReason {
  return dest.wasRead ? 'missing-write' : 'missing-line';
}

/**
 * Whether one candidate write passed a note over: it had been served the note, and another
 * session had written to the note before. Whether it cites the note is asked apart.
 */
function passedOver(rule: Rule, dest: Destination, c: Writing, note: NoteRef): Verdict {
  const inside = isWithin(c.when, rule.window);
  const shown = dest.shows(c, noteKey(note));
  if (!selected(rule, dest, c) || inside === 'no' || shown === 'no') return NO;
  // What may be another session's earlier writing to the note. A line with no session may
  // be any session's, and so may every line be to a writer with none.
  const earlier = any(
    rule.lines
      .inNote(note)
      .filter((r) => !r.byHand && r.line?.key !== dest.key)
      .filter((r) => c.session === undefined || r.session !== c.session)
      .map((r): Verdict => {
        const order = precedesWrite(r, c);
        if (order === 'no') return NO;
        if (r.session === undefined) return open('session-unknown');
        if (!r.read || r.cut) return open('line-missing');
        return order === 'yes' ? YES : open('time-unknown');
      }),
  );
  if (earlier.is === 'no') return NO;
  if (c.session === undefined) return unknownWriter(c);
  const unsure = [
    ...(inside === 'unsure' ? [open('time-unknown')] : []),
    ...(shown === 'unsure' ? [open(c.line ? 'evidence-unplaced' : unreadOf(dest))] : []),
    earlier,
  ];
  const why = whyOf(unsure);
  return why ? open(why) : YES;
}

function citesForAll(rule: Rule, dest: Destination, edge: Edge, served = true): Verdict {
  return all(
    dest.candidates.map((c) => cites(rule, dest, c, edge, served)),
    dest.candidates.some((c) => !c.line) ? unreadOf(dest) : 'time-unknown',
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
  const { lines, edges } = rule;
  const decisions: Bucket = new Map();
  const nonDecisions: Bucket = new Map();
  const unclassified: Bucket = new Map();
  const unresolved: Bucket = new Map();
  // One item for a note in each list, whichever lines speak of it.
  const items = new Map<string, Reuse['items'][number]>();
  const put = (list: Reuse['items'][number]['list'], item: Item) => {
    const id = `${list}${SEP}${item.key}`;
    const known = items.get(id)?.item;
    const miss = MISSES.find((m) => m === known?.miss || m === item.miss);
    // Only where the item says that a line names the note and was not served it is that
    // line the one it was used in. Nowhere else does naming alone give a writing that part.
    const part = (record: Cited): Cited =>
      list === 'aside' &&
      miss !== 'not-served' &&
      record.kind === 'place' &&
      record.role === 'used-in'
        ? { ...record, role: 'write' }
        : record;
    const cited = new Map(
      [...(known?.cited ?? []), ...item.cited].map(part).map((r) => [JSON.stringify(r), r]),
    );
    items.set(id, {
      list,
      item: {
        key: item.key,
        place: item.place,
        ...(miss ? { miss } : {}),
        cited: [...cited.values()],
      },
    });
  };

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
    // A candidate is given a part in the note only by its own edges: else it is a write.
    const writes = (part: (c: Writing) => Role): Cited[] =>
      candidates.map((c) => {
        const role = part(c);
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
      const names = (c: Writing) => to.some((edge) => dest.shows(c, edge) === 'yes');
      const served = (c: Writing) => dest.shows(c, key) === 'yes';
      const item = (
        list: Reuse['items'][number]['list'],
        cited: readonly Cited[],
        sources: readonly Line[] = [],
        miss?: Miss,
      ) =>
        put(list, {
          key,
          place: note,
          ...(miss ? { miss } : {}),
          cited: [...sources.map((l) => citeLine('memory', l)), ...cited],
        });
      const missOf = (why: UnresolvedReason) => MISS[why] ?? 'line-missing';
      const used = any(verdicts.filter(({ edge }) => to.includes(edge)).map((v) => v.verdict));
      if (used.is !== 'no') {
        const cited = writes((c) => (names(c) && served(c) ? 'used-in' : 'write'));
        if (used.is === 'yes') item('counted', cited, used.sources);
        else item('undecided', cited, used.sources, missOf(used.why));
        continue;
      }
      // No candidate cites the note. Each says by itself what the note then is to it: passed
      // over, named with no record of having been served it, or nothing.
      const left = candidates.map((c) => {
        const passed = passedOver(rule, dest, c, note);
        if (passed.is === 'yes') return { miss: 'not-named' as Miss, sources: [] };
        if (passed.is === 'open') return { miss: missOf(passed.why), sources: [] };
        if (dest.shows(c, key) !== 'no') return undefined;
        // Named and not served: whether it belongs to the denominator is not on record.
        const naming = any(to.map((edge) => cites(rule, dest, c, edge, false)));
        return naming.is === 'no'
          ? undefined
          : { miss: 'not-served' as Miss, sources: naming.sources };
      });
      const said = new Set(left.map((l) => l?.miss));
      const [only] = said.size === 1 ? [...said] : [];
      if (said.size === 1 && only === undefined) continue;
      // What is not on record comes first. Candidates that are each sure and do not agree
      // leave open which of them was the first.
      const why =
        MISSES.find((m) => m !== 'not-named' && m !== 'not-served' && said.has(m)) ??
        only ??
        'time-unknown';
      // What naming alone makes of a writing depends on what the whole item says (`put`).
      const cited = writes((c) => (served(c) ? 'served' : names(c) ? 'used-in' : 'write'));
      if (why === 'not-named') item('missed', cited, [], why);
      else item('aside', cited, [...new Set(left.flatMap((l) => l?.sources ?? []))], why);
    }
  };

  // Every line that was read, then those that were linked and not read. Lists keep the
  // order of the records. What is said of a line or a note does not depend on it.
  const places = new Map<string, Required<PlaceRef>>(lines.all.map((l) => [l.key, l.place]));
  if (rule.input.links.state === 'read') {
    for (const { from } of rule.input.links.records) {
      if (!isNote(from) || from.line_id === undefined || !rule.can(from.vault)) continue;
      const place = { vault: from.vault, note: from.note, line_id: from.line_id };
      if (!places.has(placeKey(place))) places.set(placeKey(place), place);
    }
  }
  for (const place of places.values()) judge(place);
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
    items: [...items.values()],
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
