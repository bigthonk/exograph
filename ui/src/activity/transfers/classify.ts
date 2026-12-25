// Which lines of one agent another agent was sent, cited or acted on. A pure function of
// answers the viewer already has: no clock, no call, no state.
//
// The rule, in one sentence: a transfer needs a record that names the line, or proves that
// it was sent. Being near it in time, in the same note, or in the same session is no such
// record; it becomes a gap, never a transfer.

import type { Author, AuthorKind, Pointer } from '../../api/generated';
import { lineBody } from '../../provenance/model';
import { gatherFacts, lineKey, lineRef, noteKey, push, type Facts, type Line } from './facts';
import {
  GAP_EXAMPLES,
  STRENGTHS,
  type Gap,
  type GapReason,
  type LineRef,
  type NoteRef,
  type RecordedCall,
  type Replaced,
  type Strength,
  type Support,
  type Transfer,
  type TransferInput,
  type TransferOptions,
  type TransferResult,
} from './types';
import { before, cutoff, whenOfCall, type When } from './when';

const ACTIONS: ReadonlySet<string> = new Set<Pointer['type']>([
  'supersedes',
  'endorses',
  'contradicts',
]);

const isAction = (name: string | undefined): name is Pointer['type'] =>
  name !== undefined && ACTIONS.has(name);

/** One name for an agent, following the caller's aliases and nothing else. */
function resolver(aliases: Readonly<Record<string, string>> = {}): (actor: string) => string {
  const names = new Map(Object.entries(aliases));
  return (actor) => {
    const path = [actor];
    for (;;) {
      const name = path.at(-1) ?? actor;
      const next = names.get(name);
      if (next === undefined) return name;
      const start = path.indexOf(next);
      // Names that lead round in a circle are one agent, called by the first of them.
      if (start >= 0) return path.slice(start).sort()[0] ?? name;
      path.push(next);
    }
  };
}

/** What an author record says: an agent's, a person's, or nobody's in particular. */
type Authorship = 'agent' | 'person' | 'unverified';
function authorship(author: Author): Authorship {
  if (author.kind === 'human') return 'person';
  if (author.kind === 'unknown' || author.origin !== 'record') return 'unverified';
  return author.actor.startsWith('agent:') ? 'agent' : 'person';
}

/** Gaps by reason, each place counted once. */
class Gaps {
  private readonly places = new Map<GapReason, Map<string, NoteRef & { line_id?: string }>>();

  constructor(missing: readonly GapReason[]) {
    for (const reason of missing) this.places.set(reason, new Map());
  }

  add(reason: GapReason, at: NoteRef & { line_id?: string }, who = ''): void {
    const found = this.places.get(reason) ?? new Map<string, NoteRef>();
    this.places.set(reason, found);
    found.set(`${noteKey(at)}\n${at.line_id ?? ''}\n${who}`, {
      vault: at.vault,
      note: at.note,
      ...(at.line_id === undefined ? {} : { line_id: at.line_id }),
    });
  }

  list(): Gap[] {
    return [...this.places].map(([reason, found]) => ({
      reason,
      count: found.size,
      examples: [...found.values()].slice(0, GAP_EXAMPLES),
    }));
  }
}

/** A read of one line by one agent. */
interface Read {
  call: RecordedCall;
  when: When;
  shown: 'named' | 'counted';
}

/** A pointer from a line of one agent to a line of another. */
interface Pointing {
  name: string;
  from: Line;
  to: Line;
}

export function classifyTransfers(
  input: TransferInput,
  options: TransferOptions = {},
): TransferResult {
  const facts = gatherFacts(input);
  const known = cutoff(options.asOf);
  const actorOf = resolver(options.aliases);
  const gaps = new Gaps([
    ...(input.calls === undefined ? (['trace-missing'] as const) : []),
    ...(input.missing ?? []),
  ]);

  // A person configured as an agent has the kind `human` and the name `agent:…`. One record
  // that says so holds for all their names, whatever other records say.
  const kinds = new Map<string, AuthorKind>();
  for (const { author, when } of facts.lines.values()) {
    if (author.origin !== 'record' || author.kind === 'unknown') continue;
    if (!when || known(when) !== 'yes') continue;
    const actor = actorOf(author.actor);
    if (kinds.get(actor) !== 'human') kinds.set(actor, author.kind);
  }
  const whose = ({ author }: Line): Authorship => {
    const by = authorship(author);
    return by === 'agent' && kinds.get(actorOf(author.actor)) === 'human' ? 'person' : by;
  };

  /**
   * Whether `line` is another agent's, as seen by `receiver`. A line whose author has no
   * record is said to be open; a person's and the receiver's own line are not.
   */
  const isOthers = (line: Line, receiver: string): boolean => {
    const by = whose(line);
    if (by === 'unverified') gaps.add('author-unverified', line.ref);
    return by === 'agent' && actorOf(line.author.actor) !== receiver;
  };

  const follow = follower(facts, known);
  const { sayingOf, countAs } = sayings(facts, known, actorOf, follow);
  const context: Context = {
    follow,
    facts,
    known,
    actorOf,
    whose,
    isOthers,
    kinds,
    sayingOf,
    countAs,
    gaps,
  };
  const { reads, noteReads } = findReads(context);
  const pointings = findPointings(context);

  // An author's retry leaves the same words in the note twice: reading both is one transfer.
  const sameWords = new Map<string, Array<Read & { receiver: string; line: Line }>>();
  for (const { receiver, line, seen } of reads.values()) {
    const key = JSON.stringify([receiver, lineKey(countAs(line))]);
    for (const read of seen) push(sameWords, key, { ...read, receiver, line });
  }

  const transfers: Transfer[] = [];
  for (const same of sameWords.values()) {
    const [first] = same.sort((a, b) => byTime(a.call, b.call) || byRef(a.line, b.line));
    if (!first) continue;
    const { receiver, line } = first;
    const chain = first.call.chain ?? [];
    const kind = kinds.get(receiver);
    transfers.push({
      id: JSON.stringify(['read', receiver, lineKey(line.ref)]),
      kind: 'read',
      source: {
        ...line.ref,
        countAs: countAs(line),
        author: line.author,
        replaced: replacedAt(line, first.when, facts, known),
      },
      receiver: { actor: receiver, chain, ...(kind ? { kind } : {}) },
      time: { at: first.call.t, basis: 'trace' },
      strength: 'sent',
      support: [supportOf(first.call, first.shown)],
      repeats: new Set(same.map((read) => read.call)).size - 1,
    });
  }

  /** What shows that the receiver had been sent the line it points at, or its note. */
  const evidenceOf = ({ from, to, name }: Pointing) => {
    const receiver = actorOf(from.author.actor);
    const support: Support[] = [{ kind: 'link', name, from: from.ref }];
    const earlier = reads
      .get(readKey(receiver, to))
      ?.seen.find((read) => before(read.when, from.when));
    const ofNote = noteReads
      .get(`${receiver}\n${noteKey(to.ref)}`)
      ?.find((read) => before(read.when, from.when));
    const served = facts.links.find(
      (link) =>
        link.kind === 'evidence' &&
        link.from.line_id === from.ref.line_id &&
        noteKey(link.from) === noteKey(from.ref) &&
        noteKey(link.to) === noteKey(to.ref),
    );
    if (earlier) support.push(supportOf(earlier.call, earlier.shown));
    else if (ofNote) support.push(supportOf(ofNote.call, 'note'));
    if (served) {
      const { vault, note, checksum } = served.to;
      support.push({ kind: 'read-set', note: { vault, note }, checksum });
    }
    const strength: Strength = earlier
      ? 'named-after-line'
      : ofNote || served
        ? 'named-after-note'
        : 'named';
    return { to, name, support, strength };
  };

  for (const same of pointings.values()) {
    const from = same[0]?.from;
    const time = from?.time;
    if (!from || !time) continue;
    const receiver = actorOf(from.author.actor);
    // The first line that says it may point at the source and at its second writing.
    const [best] = same
      .filter((pointing) => pointing.from === from)
      .map(evidenceOf)
      .sort(
        (a, b) =>
          STRENGTHS.indexOf(b.strength) - STRENGTHS.indexOf(a.strength) || byRef(a.to, b.to),
      );
    if (!best) continue;
    const { to, name, support, strength } = best;
    transfers.push({
      id: JSON.stringify([
        isAction(name) ? name : 'citation',
        receiver,
        lineKey(to.ref),
        lineKey(from.ref),
      ]),
      kind: isAction(name) ? 'action' : 'citation',
      ...(isAction(name) ? { action: name } : {}),
      source: {
        ...to.ref,
        countAs: countAs(to),
        author: to.author,
        replaced: replacedAt(to, from.when, facts, known, same),
      },
      receiver: { actor: receiver, chain: from.author.chain, kind: from.author.kind },
      destination: from.ref,
      time,
      strength,
      support,
      repeats: new Set(same.map((pointing) => pointing.from)).size - 1,
    });
  }

  findUnlinkedWrites(context, reads, pointings);
  for (const at of input.notAsked ?? []) {
    const line = facts.lines.get(lineKey(at));
    if (!line || whose(line) !== 'agent' || !line.when || known(line.when) !== 'yes') continue;
    gaps.add('served-not-asked', line.ref);
  }

  return { transfers: sorted(transfers), gaps: gaps.list() };
}

const KINDS = ['read', 'citation', 'action'];

function sorted(transfers: Transfer[]): Transfer[] {
  // The write log cuts a time to its second, so the write may be as late as its end.
  const at = ({ time }: Transfer) => Date.parse(time.at) + (time.basis === 'write-log' ? 999 : 0);
  return transfers.sort(
    (a, b) =>
      at(a) - at(b) ||
      KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind) ||
      (a.id < b.id ? -1 : a.id > b.id ? 1 : 0),
  );
}

const byTime = (a: RecordedCall, b: RecordedCall) => a.t.localeCompare(b.t) || a.seq - b.seq;
const byRef = (a: Line, b: Line) => lineKey(a.ref).localeCompare(lineKey(b.ref));

/** The pointers at lines in a line's text, `[[title#^id…`. */
const POINTERS = /\[\[([^[\]|]*?)\s*#\^([0-9a-f]{12})/g;

/**
 * Finds the line that a pointer in the text of `from` reaches. `followed` is false when no link
 * is at hand for it, and `to` is missing when no record of the line is.
 */
type Follow = (from: Line, title: string, id: string) => { followed: boolean; to?: Line };

function follower(facts: Facts, known: Known): Follow {
  /** By the line that points and the id: the notes that have the line. */
  const targets = new Map<string, Map<string, Line | undefined>>();
  for (const link of facts.links) {
    const from = lineRef(link.from);
    const to = lineRef(link.to);
    if (link.kind !== 'relation' || !from || !to) continue;
    const key = `${lineKey(from)}\n${to.line_id}`;
    const notes = targets.get(key) ?? new Map<string, Line | undefined>();
    targets.set(key, notes.set(noteKey(to), facts.lines.get(lineKey(to))));
  }
  // A line copied to another note has the same id there. Which of the two a pointer means is
  // told by its title, and where a title leads by the pointers that leave no choice.
  const titleKey = (from: Line, title: string) => `${from.ref.vault}\n${title.trim()}`;
  const titles = new Map<string, string>();
  for (const line of facts.lines.values()) {
    if (line.text === undefined || !line.when || known(line.when) !== 'yes') continue;
    for (const [, title = '', id = ''] of line.text.matchAll(POINTERS)) {
      const [note, ...others] = targets.get(`${lineKey(line.ref)}\n${id}`)?.keys() ?? [];
      if (note !== undefined && others.length === 0) titles.set(titleKey(line, title), note);
    }
  }
  return (from, title, id) => {
    const notes = targets.get(`${lineKey(from.ref)}\n${id}`);
    if (!notes) return { followed: false };
    const [only] = notes.values();
    const to = notes.size === 1 ? only : notes.get(titles.get(titleKey(from, title)) ?? '');
    return { followed: true, ...(to ? { to } : {}) };
  };
}

/**
 * What a line says and whose it is, without its stamp, and the line that stands for all of its
 * note that say the same. A retry on another day, or after a change of model or client, has
 * another stamp and so another line id. A line whose text was not read stands for itself, and
 * so does one that may be later than the cutoff.
 */
function sayings(
  facts: Facts,
  known: Known,
  actorOf: (actor: string) => string,
  follow: Follow,
): Pick<Context, 'sayingOf' | 'countAs'> {
  let stands = new Map<string, LineRef>();
  const countAs = (line: Line) => stands.get(lineKey(line.ref)) ?? line.ref;
  // Pointers at two lines that say the same say the same: both get the id of the one.
  const sayingOf = (line: Line) =>
    JSON.stringify([
      actorOf(line.author.actor),
      line.category,
      line.text === undefined
        ? lineKey(line.ref)
        : lineBody(line.text).replace(POINTERS, (all, title: string, id: string) => {
            const { to } = follow(line, title, id);
            return to ? `[[${title}#^${countAs(to).line_id}` : all;
          }),
    ]);

  const inOrder = [...facts.lines.values()]
    .filter((line) => !line.when || known(line.when) === 'yes')
    .sort(
      (a, b) =>
        ascending(a.number, b.number) || ascending(a.when?.from, b.when?.from) || byRef(a, b),
    );
  // Lines found to say the same can make lines that point at them say the same, and so on.
  for (let found = -1; found !== stands.size;) {
    found = stands.size;
    const first = new Map<string, LineRef>();
    const next = new Map<string, LineRef>();
    for (const line of inOrder) {
      const key = `${noteKey(line.ref)}\n${sayingOf(line)}`;
      const one = first.get(key);
      if (one) next.set(lineKey(line.ref), one);
      else first.set(key, line.ref);
    }
    stands = next;
  }
  return { sayingOf, countAs };
}

/** Smaller numbers first, and none last. */
const ascending = (a = Infinity, b = Infinity) => (a === b ? 0 : a - b);

const readKey = (receiver: string, line: Line) => `${receiver}\n${lineKey(line.ref)}`;

const supportOf = (call: RecordedCall, shown: 'named' | 'counted' | 'note'): Support => ({
  kind: 'read',
  t: call.t,
  session: call.session,
  seq: call.seq,
  shown,
});

type Known = ReturnType<typeof cutoff>;

/** What every step below needs. */
interface Context {
  facts: Facts;
  known: Known;
  actorOf: (actor: string) => string;
  whose: (line: Line) => Authorship;
  isOthers: (line: Line, receiver: string) => boolean;
  kinds: ReadonlyMap<string, AuthorKind>;
  follow: Follow;
  sayingOf: (line: Line) => string;
  countAs: (line: Line) => LineRef;
  gaps: Gaps;
}

type Reads = Map<string, { receiver: string; line: Line; seen: Read[] }>;

/** How many places a recorded call holds at most (`touched` in api-v1.json). */
const MOST_PLACES = 50;

/** The note a successful `read` of a note answered with. */
function noteRead(call: RecordedCall): NoteRef | undefined {
  const at = call.subject;
  if (call.tool !== 'read' || !call.ok || at?.kind !== 'note') return undefined;
  return at.vault === undefined || at.note === undefined
    ? undefined
    : { vault: at.vault, note: at.note };
}

/**
 * The reads that surely sent an agent another agent's line.
 *
 * A call names lines in `touched` only for a `detailed` read, with one exception: every read
 * also names the lines that replace a line it sent, by id alone, wherever they stand. So a
 * line that replaces another is not taken as sent because a call names it.
 *
 * What the call always has is how many lines of text it sent (`counts.lines`, n). They are
 * consecutive, so in a note of T lines every span of n holds the line numbered p when p <= n
 * and T - p < n. That needs today's numbers only: a note grows by whole lines, which can
 * raise p and T - p and never lower them. A read that sent more lines than the note has now
 * shows that lines were taken out since, and then the numbers prove nothing.
 */
function findReads({ facts, known, actorOf, isOthers, kinds, gaps }: Context): {
  reads: Reads;
  noteReads: Map<string, Array<{ call: RecordedCall; when: When }>>;
} {
  const reads: Reads = new Map();
  const noteReads = new Map<string, Array<{ call: RecordedCall; when: When }>>();
  const open: Array<{ receiver: string; line: Line; reason: GapReason }> = [];

  for (const call of [...facts.calls].sort(byTime)) {
    const at = noteRead(call);
    const when = whenOfCall(call);
    const actor = call.chain?.at(-1);
    if (!at || !facts.isReadable(at.vault) || !when || known(when) !== 'yes') continue;
    if (!actor?.startsWith('agent:') || kinds.get(actorOf(actor)) === 'human') continue;
    const receiver = actorOf(actor);
    const ofNote = `${receiver}\n${noteKey(at)}`;
    push(noteReads, ofNote, { call, when });

    // What a read of a note names is in its own vault, where alone its pointers reach.
    const places = (call.touched ?? []).filter((place) => place.vault === at.vault);
    const named = new Set(
      places.flatMap((place) =>
        place.note === at.note && place.line_id !== undefined ? [place.line_id] : [],
      ),
    );
    const inNote = facts.byNote.get(noteKey(at)) ?? [];
    for (const line_id of named) {
      if (!facts.lines.has(lineKey({ ...at, line_id }))) {
        gaps.add('line-unknown', { ...at, line_id });
      }
    }
    // One line named for its own sake: the read was `detailed`, and named all it sent.
    const detailed = inNote.some((line) => named.has(line.ref.line_id) && !replaces(line));
    // The server keeps the first places of a call; past them, a line not named may be sent.
    const allNamed = places.length < MOST_PLACES;
    const n = call.counts?.lines;
    const length = facts.lengths.get(noteKey(at));

    for (const line of inNote) {
      if (line.when && known(line.when) === 'no') continue;
      const isNamed = named.has(line.ref.line_id);
      const counted =
        n !== undefined &&
        length !== undefined &&
        line.number !== undefined &&
        n <= length &&
        line.number <= n &&
        length - line.number < n;
      if (detailed && allNamed && !isNamed) continue; // not in the span, whatever the count
      if (before(when, line.when)) {
        // Written later. A call that names it all the same contradicts the write's time.
        if (isNamed && isOthers(line, receiver)) gaps.add('out-of-order', line.ref);
        continue;
      }
      if (!isOthers(line, receiver)) continue;
      const shown =
        isNamed && !replaces(line)
          ? 'named'
          : counted && (isNamed || before(line.when, when))
            ? 'counted'
            : undefined;
      if (shown === undefined) {
        open.push({ receiver, line, reason: counted ? 'time-unclear' : 'read-lines-unknown' });
        continue;
      }
      const key = readKey(receiver, line);
      const read = reads.get(key) ?? { receiver, line, seen: [] };
      reads.set(key, read);
      read.seen.push({ call, when, shown });
    }
  }
  for (const { receiver, line, reason } of open) {
    if (!reads.has(readKey(receiver, line))) gaps.add(reason, line.ref, receiver);
  }
  return { reads, noteReads };
}

/** Whether the line is there to replace another (`superseded` is its old spelling). */
const replaces = (line: Line) => line.category === 'supersedes' || line.category === 'superseded';

/**
 * The pointers from an agent's line at another agent's line, those that say the same of the
 * same line under one key, earliest first.
 */
function findPointings(context: Context): Map<string, Pointing[]> {
  const { facts, known, actorOf, whose, isOthers, sayingOf, countAs, gaps } = context;
  // One line can point at another more than once; what it does to it counts, not the mention.
  const pairs = new Map<string, Pointing>();
  const noteOnly = new Map<string, LineRef>();
  const lineNamed = new Set<string>(); // by the naming line and the note of the named one
  for (const link of facts.links) {
    const { name = '' } = link;
    const at = lineRef(link.from);
    // A relation line, `- depends_on [[Note]]`, has no id and no author of its own.
    if (link.kind !== 'relation' || !at) continue;
    const from = facts.lines.get(lineKey(at));
    if (!from) {
      gaps.add('line-unknown', at);
      continue;
    }
    if (from.when && known(from.when) === 'no') continue;
    const by = whose(from);
    if (by === 'unverified') gaps.add('author-unverified', at);
    if (by !== 'agent') continue;
    const receiver = actorOf(from.author.actor);
    if (!from.when) {
      gaps.add('time-unclear', at);
      continue;
    }
    const recorded = known(from.when);
    if (recorded === 'unclear') gaps.add('time-unclear', at);
    if (recorded !== 'yes') continue;

    const target = lineRef(link.to);
    if (!target) {
      const others = (facts.byNote.get(noteKey(link.to)) ?? []).filter(
        (line) =>
          !before(from.when, line.when) &&
          !(line.when && known(line.when) === 'no') &&
          isOthers(line, receiver),
      );
      if (others.length > 0) noteOnly.set(`${lineKey(at)}\n${noteKey(link.to)}`, at);
      continue;
    }
    lineNamed.add(`${lineKey(at)}\n${noteKey(target)}`);
    const to = facts.lines.get(lineKey(target));
    if (!to) {
      gaps.add('line-unknown', target);
      continue;
    }
    if ((to.when && known(to.when) === 'no') || !isOthers(to, receiver)) continue;
    if (before(from.when, to.when)) {
      gaps.add('out-of-order', at);
      continue;
    }
    const pair = `${lineKey(at)}\n${lineKey(target)}`;
    if (!pairs.has(pair) || isAction(name)) pairs.set(pair, { name, from, to });
  }

  for (const [key, at] of noteOnly) {
    if (!lineNamed.has(key)) gaps.add('names-note-only', at);
  }

  // Also when the line acts on the one writing of a source and mentions the other.
  const sourceKey = ({ from, to }: Pointing) => `${lineKey(from.ref)}\n${lineKey(countAs(to))}`;
  const acted = new Set([...pairs.values()].filter((p) => isAction(p.name)).map(sourceKey));

  const same = new Map<string, Pointing[]>();
  for (const pointing of pairs.values()) {
    const { from, to, name } = pointing;
    if (!isAction(name) && acted.has(sourceKey(pointing))) continue;
    const key = JSON.stringify([
      sayingOf(from),
      lineKey(countAs(to)),
      isAction(name) ? name : 'citation',
    ]);
    push(same, key, pointing);
  }
  for (const pointings of same.values()) {
    pointings.sort(
      (a, b) => (a.from.when?.to ?? 0) - (b.from.when?.to ?? 0) || byRef(a.from, b.from),
    );
  }
  return same;
}

/** Whether `line` had been replaced by the time of its use. `own` are the lines that use it. */
function replacedAt(
  line: Line,
  used: When | undefined,
  facts: Facts,
  known: Known,
  own: readonly Pointing[] = [],
): Replaced {
  if (line.replacedBy === undefined) return 'unknown';
  let state: Replaced = 'none';
  for (const ref of line.replacedBy) {
    if (own.some(({ from }) => lineKey(from.ref) === lineKey(ref))) continue;
    const when = facts.lines.get(lineKey(ref))?.when;
    const recorded = when ? known(when) : 'unclear';
    if (recorded === 'no') continue;
    if (before(when, used)) return 'before';
    if (state !== 'unknown') {
      state = recorded === 'yes' && before(used, when) ? 'after' : 'unknown';
    }
  }
  return state;
}

/**
 * Writes that followed a read of another agent's line in the same session, or that the write
 * log says were made after its note was served, and that point at no such line. They may rest
 * on it and they may not: the records do not say.
 */
function findUnlinkedWrites(
  { facts, known, actorOf, whose, follow, gaps }: Context,
  reads: Reads,
  pointings: Map<string, Pointing[]>,
): void {
  const linked = new Set([...pointings.values()].flat().map((p) => lineKey(p.from.ref)));
  // Lines with a pointer that is not followed to a line, which may be another agent's: these
  // are not known to name nothing. Where the link is there, `findPointings` tells of the line.
  for (const line of facts.lines.values()) {
    const key = lineKey(line.ref);
    if (whose(line) !== 'agent' || !line.when || known(line.when) !== 'yes') continue;
    const ends = [...(line.text === undefined ? [] : lineBody(line.text).matchAll(POINTERS))].map(
      ([, title = '', id = '']) => follow(line, title, id),
    );
    const cut = line.text === undefined && !linked.has(key);
    if (cut || ends.some((end) => !end.followed)) gaps.add('pointer-unresolved', line.ref);
    if (cut || ends.some((end) => !end.to)) linked.add(key);
  }
  const unlinked = (line: Line, receiver?: string) =>
    !linked.has(lineKey(line.ref)) &&
    whose(line) === 'agent' &&
    (receiver === undefined || actorOf(line.author.actor) === receiver) &&
    line.when !== undefined &&
    known(line.when) === 'yes';

  const bySession = new Map<string, Line[]>();
  for (const line of facts.lines.values()) {
    const session = line.write_id?.split('.')[0];
    if (session) push(bySession, session, line);
  }
  for (const { receiver, seen } of reads.values()) {
    for (const { call, when } of seen) {
      for (const line of bySession.get(call.session) ?? []) {
        if (unlinked(line, receiver) && before(when, line.when)) {
          gaps.add('write-names-nothing', line.ref);
        }
      }
    }
  }
  for (const link of facts.links) {
    const at = lineRef(link.from);
    const line = link.kind === 'evidence' && at ? facts.lines.get(lineKey(at)) : undefined;
    if (!line || !unlinked(line)) continue;
    const receiver = actorOf(line.author.actor);
    const others = (facts.byNote.get(noteKey(link.to)) ?? []).some(
      (other) =>
        whose(other) === 'agent' &&
        actorOf(other.author.actor) !== receiver &&
        before(other.when, line.when),
    );
    if (others) gaps.add('write-names-nothing', line.ref);
  }
}
