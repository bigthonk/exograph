// The seven values. Each counts distinct things, never calls, reads or minutes, and each
// keeps the records it counted. `words.ts` says the same rules to the reader; README.md
// holds the table of events and denominators.

import type { GraphEdge } from '../../api/generated';
import { isOwnCall } from '../../live/own';
import { isPerson } from '../../provenance';
import {
  buildDownstreamBreakdown,
  destinationCandidatesFor,
  evaluateDestinationCandidates,
  namesEdge,
  ownEdgesOf,
  unreadDestinationsFor,
  writeViewOf,
} from './breakdown';
import {
  citeLine,
  coverageOf,
  edgesOf,
  isWithin,
  linesOf,
  momentOfDay,
  noteKey,
  placeKey,
  precedes,
  precedesWrite,
  reads,
  timeOf,
  type Answer,
  type Edges,
  type Line,
  type Lines,
  type Moment,
  type Window,
  type WriteView,
} from './records';
import type {
  Cited,
  FeedName,
  Item,
  Miss,
  NoteRef,
  PlaceRef,
  Reason,
  SourceTrace,
  Value,
  ValueId,
  ValueInput,
  ValueReport,
} from './types';

interface Context {
  input: ValueInput;
  window: Window;
  can: (vault: string | undefined) => boolean;
  lines: Lines;
  edges: Edges;
}

/** An event lists at most this many places (docs/ui/DESIGN.md, section 8.6). */
const PLACES = 50;
/** Relation edges that are pointers or mentions, not a relationship someone recorded. */
const NOT_RELATIONSHIPS = new Set(['mentions', 'src', 'endorses', 'supersedes', 'contradicts']);

type List = 'counted' | 'missed' | 'undecided' | 'aside';

/** The items of one value, each in one of three lists, once. */
class Tally {
  readonly counted = new Map<string, Item>();
  readonly missed = new Map<string, Item>();
  /** It may have been counted, had the records said more. */
  readonly undecided = new Map<string, Item>();
  /** The records do not say whether it belongs to the denominator. */
  readonly aside = new Map<string, Item>();

  /** Adds an item, or its records to the item already there. */
  add(list: List, item: Item) {
    const cited = new Map<string, Cited>();
    for (const record of [...(this[list].get(item.key)?.cited ?? []), ...item.cited]) {
      cited.set(JSON.stringify(record), record);
    }
    this[list].set(item.key, { ...item, cited: [...cited.values()] });
  }

  value(id: Exclude<ValueId, 'avoided'>, reasons: readonly Reason[]): Value {
    // One memory may have several records. One use of it is enough to count it, and a use
    // that may have been outweighs one that was not.
    const seen = new Set<string>();
    const [counted, open, missed, aside] = [
      this.counted,
      this.undecided,
      this.missed,
      this.aside,
    ].map((list) => [...list.values()].filter(({ key }) => !seen.has(key) && seen.add(key))) as [
      Item[],
      Item[],
      Item[],
      Item[],
    ];
    const undecided = [...open, ...aside];
    const seenReasons = new Set<string>();
    const all: Reason[] = [];
    for (const reason of undecided.length > 0
      ? [...reasons, { kind: 'undecided' as const }]
      : reasons) {
      const key = JSON.stringify(reason);
      if (!seenReasons.has(key)) {
        seenReasons.add(key);
        all.push(reason);
      }
    }
    return {
      id,
      state: all.length > 0 ? 'partial' : 'complete',
      count: counted.length,
      of: counted.length + missed.length,
      counted,
      missed,
      undecided,
      reasons: all,
    };
  }
}

/** The reservations of the feeds a value needs, and of those that only sharpen it. */
function cover(
  { input, window }: Context,
  needed: readonly FeedName[],
  helpful: readonly FeedName[] = [],
): { blocked: Reason[] | null; reasons: Reason[] } {
  const blocked: Reason[] = [];
  const reasons: Reason[] = [];
  for (const name of needed) {
    const coverage = coverageOf(name, input[name], window);
    (coverage.usable ? reasons : blocked).push(...coverage.reasons);
  }
  for (const name of helpful) reasons.push(...coverageOf(name, input[name], window).reasons);
  return { blocked: blocked.length > 0 ? blocked : null, reasons };
}

function unavailable(id: ValueId, reasons: readonly Reason[]): Value {
  return { id, state: 'unavailable', reasons };
}

function noteOf({ vault, note }: NoteRef): NoteRef {
  return { vault, note };
}

function anyOf(answers: readonly Answer[]): Answer {
  return answers.includes('yes') ? 'yes' : answers.includes('unsure') ? 'unsure' : 'no';
}

// ---- recalled ----

/** Notes an agent opened with `read`, of those a search showed it or it opened. */
function recalled(ctx: Context): Value {
  const { input, window, can } = ctx;
  const { blocked, reasons } = cover(ctx, ['calls']);
  if (blocked || input.calls.state !== 'read') return unavailable('recalled', blocked ?? []);
  const opened = new Map<string, { place: NoteRef; cited: Map<string, Cited> }>();
  const shown = new Map<string, { place: NoteRef; cited: Map<string, Cited> }>();
  // A note the session wrote to is its own work: opening it again is no recall.
  const own = new Set<string>();
  let cut = false;
  const calls = [...input.calls.records].sort((a, b) => a.seq - b.seq);
  for (const call of calls) {
    if (!call.ok || !call.chain?.at(-1)?.startsWith('agent:')) continue;
    if (isOwnCall(call, input.viewer)) continue;
    const { session } = call;
    if (call.write) own.add(`${session}\u0000${noteKey(call.write)}`);
    const t = timeOf(call.t);
    if (t === undefined || isWithin({ from: t, to: t }, window) !== 'yes') continue;
    const reading = call.tool === 'read';
    if (!reading && call.tool !== 'search') continue;
    const places = reading ? (call.subject ? [call.subject] : []) : (call.touched ?? []);
    if (!reading && Math.max(places.length, call.counts?.hits ?? 0) >= PLACES) cut = true;
    for (const { kind, vault, note } of places) {
      if (kind !== 'note' || vault === undefined || note === undefined || !can(vault)) continue;
      const place = { vault, note };
      const key = noteKey(place);
      if (own.has(`${session}\u0000${key}`)) continue;
      const into = reading ? opened : shown;
      const entry = into.get(key) ?? { place, cited: new Map<string, Cited>() };
      into.set(key, entry);
      // One call per session is enough to show it; repeats and retries say nothing more.
      if (!entry.cited.has(session)) {
        const { seq, tool } = call;
        entry.cited.set(session, { kind: 'call', seq, session, tool, t: call.t });
      }
    }
  }
  const tally = new Tally();
  for (const [key, { place, cited }] of opened) {
    tally.add('counted', { key, place, cited: [...cited.values()] });
  }
  for (const [key, { place, cited }] of shown) {
    tally.add('missed', { key, place, miss: 'only-shown', cited: [...cited.values()] });
  }
  if (cut && !reasons.some((r) => r.kind === 'gap' && r.feed === 'calls' && r.gap === 'cut')) {
    reasons.push({ kind: 'gap', feed: 'calls', gap: 'cut' });
  }
  return tally.value('recalled', reasons);
}

// ---- reused ----

function viewOf(line: Line): WriteView {
  return { session: line.session, write_id: line.obs.write_id, when: line.when };
}

/**
 * Notes that a line names, of the notes its writer had been served, where another session
 * had written the note's line before. Serving alone and naming alone are not enough.
 */
function reused(ctx: Context): Value {
  const { input, window, can, lines, edges } = ctx;
  const { blocked, reasons } = cover(ctx, ['lines', 'links'], ['writes']);
  if (blocked) return unavailable('reused', blocked);
  const tally = new Tally();
  for (const rep of lines.all) {
    const candidates = destinationCandidatesFor(input, lines, rep.place);
    if (candidates.length === 0) continue;
    // Selected writes of the line that the read did not return and that may be its first.
    const unread = unreadDestinationsFor(input, rep.place, candidates);
    const primary = candidates[0] as Line;
    const inside = anyOf(candidates.map((c) => isWithin(c.when, window)));
    if (inside === 'no') continue;
    // Each write is judged by its own edges: what a later writing of the same words was
    // served, or names, says nothing of the first.
    const own = ownEdgesOf(edges, rep, candidates, unread);
    const { served, named } = own;
    const anySession = candidates.some((c) => c.session !== undefined);
    if (!anySession && (served.size === 0 || named.length === 0)) continue;
    const about = new Map<string, NoteRef>();
    for (const key of served) {
      const [vault = '', note = ''] = key.split('\u0000');
      about.set(key, { vault, note });
    }
    for (const { to } of named) about.set(noteKey(to), noteOf(to));

    for (const [key, place] of about) {
      const targets = named.filter(({ to }) => noteKey(to) === key);
      if (!anySession && targets.length === 0) continue;
      const written = lines.of(place).filter((l) => l.session !== undefined && l.key !== rep.key);
      const noteOnly = lines.noteOnlyObsOf(place).filter((w) => !w.cut);
      const earlierFor = (c: WriteView) => {
        if (c.session === undefined) return 'no' as const;
        return anyOf([
          ...written.filter((l) => l.session !== c.session).map((l) => precedesWrite(viewOf(l), c)),
          ...noteOnly.filter((w) => w.session !== c.session).map((w) => precedesWrite(w, c)),
        ]);
      };
      const earlierEach = candidates.map((c) => earlierFor(viewOf(c)));
      const earlier = anyOf([...earlierEach, ...unread.map((u) => earlierFor(writeViewOf(u)))]);
      const servedEach = candidates.map((c) => own.of(c).served.has(key));
      // No write of the line was served the note: its naming is then judged as it stands,
      // to say whether the note may belong to the denominator.
      const servedNone = !served.has(key);

      // Use the shared eligibility evaluator so source-note counting and the downstream
      // breakdown agree on every confirmed, excluded, and unresolved edge.
      const outcomes = targets.map((edge) =>
        evaluateDestinationCandidates(
          candidates,
          edge,
          {
            of: (c) => namesEdge(own.of(c), edge) && (servedNone || own.of(c).served.has(key)),
            unread: true,
          },
          window,
          lines,
          can,
          unread,
        ),
      );
      const confirmed = outcomes.filter(
        (o): o is Extract<(typeof outcomes)[number], { status: 'confirmed' }> =>
          o.status === 'confirmed',
      );
      const unresolved = outcomes.filter(
        (o): o is Extract<(typeof outcomes)[number], { status: 'unresolved' }> =>
          o.status === 'unresolved',
      );
      if (earlier === 'no' && confirmed.length === 0 && unresolved.length === 0) continue;

      const confirmedSources = confirmed.flatMap((o) => o.sources);
      const unresolvedSources = unresolved.flatMap((o) => o.sources);
      const miss: Miss = unresolved.some(
        (o) => o.reason === 'line-missing' || o.reason === 'missing-write',
      )
        ? 'line-missing'
        : unresolved.some((o) => o.reason === 'session-unknown')
          ? 'session-unknown'
          : 'time-unknown';
      const citedSources = confirmedSources.length > 0 ? confirmedSources : unresolvedSources;
      const cited = [
        ...citedSources.map((l) => citeLine('memory', l)),
        citeLine(confirmed.length === 0 && unresolved.length === 0 ? 'served' : 'used-in', primary),
      ];

      if (servedNone) {
        if (confirmed.length > 0 || unresolved.length > 0) {
          tally.add('aside', { key, place, miss: 'not-served', cited });
        }
      } else if (confirmed.length > 0) {
        tally.add('counted', { key, place, cited });
      } else if (unresolved.length > 0) {
        tally.add('undecided', { key, place, miss, cited });
      } else if (
        // A miss is definite when every write that can be the line's first shows it by
        // itself, however many are tied: that write was served the note, and another
        // session had written the note before. A write that was not read shows nothing.
        unread.length === 0 &&
        candidates.every(
          (c, i) => servedEach[i] && isWithin(c.when, window) === 'yes' && earlierEach[i] === 'yes',
        )
      ) {
        tally.add('missed', { key, place, miss: 'not-named', cited });
      } else {
        const miss: Miss = unread.length > 0 ? 'line-missing' : 'time-unknown';
        tally.add('aside', { key, place, miss, cited });
      }
    }
  }
  const breakdown = buildDownstreamBreakdown(input, window, can, lines, edges);
  // Propagate unresolved unread-destination candidate uses into the source-note tally so
  // an unread destination cannot leave a cited note as a definite `not-named` miss.
  for (const group of breakdown.unresolved) {
    if (group.place.line_id === undefined || lines.get(group.place)) continue;
    for (const citation of group.citations) {
      const note = noteOf(citation.target);
      const miss: Miss =
        citation.unresolvedReason === 'session-unknown'
          ? 'session-unknown'
          : citation.unresolvedReason === 'time-unknown'
            ? 'time-unknown'
            : 'line-missing';
      tally.add('undecided', {
        key: noteKey(note),
        place: note,
        miss,
        cited: [
          {
            kind: 'place',
            role: 'used-in',
            ...group.place,
            ...(group.t === undefined ? {} : { t: group.t }),
            ...(group.write_id === undefined ? {} : { write_id: group.write_id }),
          },
        ],
      });
    }
  }
  const extraReasons: Reason[] = [...reasons];
  const unresolvedReasons = breakdown.unresolved.flatMap((g) => g.unresolvedReasons ?? []);
  if (
    breakdown.unclassified.length > 0 ||
    unresolvedReasons.some(
      (r) => r === 'missing-identity' || r === 'missing-line' || r === 'cut-destination',
    )
  ) {
    extraReasons.push({ kind: 'unclassified' });
  }
  if (
    unresolvedReasons.some(
      (r) =>
        r === 'time-unknown' ||
        r === 'line-missing' ||
        r === 'session-unknown' ||
        r === 'missing-write',
    )
  ) {
    extraReasons.push({ kind: 'undecided' });
  }
  const result = tally.value('reused', extraReasons);
  return result.state === 'unavailable' || result.state === 'estimate'
    ? result
    : { ...result, breakdown };
}

// ---- replacements ----

interface Replacement {
  line: Line | undefined;
  /** From when it held: from its writing, or from the later day it gives. */
  when: Moment;
  /** Whether it held by the end of the window. */
  holds: Answer;
}

const ALWAYS: Moment = { from: -Infinity, to: Infinity };

function startOf({ obs, when }: Line): Moment {
  const from = obs.valid?.from;
  // Both are days of the server's own zone, so they compare as they are.
  if (from === undefined || (obs.written !== undefined && from <= obs.written)) return when;
  const day = momentOfDay(from);
  if (!day) return when;
  // The day starts at a midnight from UTC+14 to UTC-12.
  const midnight = { from: day.from, to: day.from + 26 * 3_600_000 };
  return { from: Math.max(when.from, midnight.from), to: Math.max(when.to, midnight.to) };
}

function replacementsOf(ctx: Context, line: Line): Replacement[] {
  const { window, lines, can } = ctx;
  return (line.obs.superseded_by ?? []).flatMap((loc): Replacement[] => {
    if (!can(loc.vault)) return [];
    const by = lines.get(loc);
    if (!by) return [{ line: undefined, when: ALWAYS, holds: 'unsure' }];
    const when = startOf(by);
    return [{ line: by, when, holds: isWithin(when, { since: -Infinity, until: window.until }) }];
  });
}

/** Whether nothing had replaced the line when the window ended, and why that is not known. */
function stands(ctx: Context, line: Line): { answer: Answer; miss?: Miss } {
  const replacements = replacementsOf(ctx, line);
  const replaced = anyOf(replacements.map(({ holds }) => holds));
  if (replaced !== 'unsure') return { answer: replaced === 'yes' ? 'no' : 'yes' };
  const unread = replacements.some((replacement) => !replacement.line);
  return { answer: 'unsure', miss: unread ? 'line-missing' : 'time-unknown' };
}

// ---- reinforced ----

interface Origins {
  /** The ends of the citations that could be followed. */
  roots: Map<string, Cited>;
  /** Every citation was followed to its end. */
  sure: boolean;
}

function originReader(ctx: Context): (line: Line) => Origins {
  const { input, can, edges } = ctx;
  const traces = new Map<string, SourceTrace>();
  if (input.origins.state === 'read') {
    for (const trace of input.origins.records) {
      if (!can(trace.vault)) continue;
      const known = traces.get(noteKey(trace));
      if (!known || (known.complete && !trace.complete)) traces.set(noteKey(trace), trace);
    }
  }
  const follow = (place: NoteRef, path: ReadonlySet<string>, done: Set<string>, out: Origins) => {
    const key = noteKey(place);
    const trace = traces.get(key);
    // A citation that comes back to itself, or was not followed, has no known origin.
    if (path.has(key) || !trace) {
      out.sure = false;
      return;
    }
    if (done.has(key)) return;
    done.add(key);
    const cites = trace.cites.filter(({ vault }) => can(vault));
    if (!trace.complete || cites.length < trace.cites.length) out.sure = false;
    else if (cites.length === 0) {
      out.roots.set(key, { kind: 'place', role: 'origin', ...noteOf(place) });
    }
    const next = new Set(path).add(key);
    for (const cite of cites) follow(cite, next, done, out);
  };
  return (line) => {
    const { obs } = line;
    const out: Origins = { roots: new Map(), sure: true };
    const cited = edges.relations(line).filter(({ name }) => name === 'src');
    const code = edges.code(line);
    const files = new Map<string, Cited>();
    for (const loc of code) {
      const { repo } = loc;
      const whole = !('path' in loc);
      const key = whole ? `${repo}\u0000@${loc.commit}` : `${repo}\u0000${loc.path}`;
      files.set(key, {
        kind: 'code',
        repo,
        ...(whole ? { commit: loc.commit } : { path: loc.path }),
      });
    }
    const targets = new Set(obs.sources.map(({ target }) => target));
    if (
      obs.sources.some(({ resolved }) => !resolved) ||
      new Set(cited.map(({ to }) => noteKey(to))).size < targets.size ||
      code.length < new Set(obs.anchors.map(({ anchor }) => anchor)).size ||
      obs.unsourced !== undefined
    ) {
      out.sure = false;
    }
    const done = new Set<string>();
    for (const { to } of cited) follow(to, new Set(), done, out);
    for (const [key, record] of files) out.roots.set(key, record);
    if (out.roots.size === 0) out.sure = false;
    return out;
  };
}

/** Standing claims whose endorsement cites an origin nothing before it cited. */
function reinforced(ctx: Context): Value {
  const { window, lines, edges } = ctx;
  const { blocked, reasons } = cover(ctx, ['lines', 'links', 'origins'], ['writes']);
  if (blocked) return unavailable('reinforced', blocked);
  const tally = new Tally();
  const originsOf = originReader(ctx);
  const upTo = { since: -Infinity, until: window.until };
  const claims = new Map<string, { place: PlaceRef; endorsements: Line[]; unread: boolean }>();
  for (const { from, to } of edges.between('endorses')) {
    const endorsement = lines.get(from);
    const key = placeKey(to);
    const entry = claims.get(key) ?? { place: to, endorsements: [], unread: false };
    claims.set(key, entry);
    if (!endorsement) entry.unread = true;
    // An endorsement that was itself replaced no longer speaks for the claim.
    else if (
      isWithin(endorsement.when, upTo) !== 'no' &&
      stands(ctx, endorsement).answer !== 'no'
    ) {
      entry.endorsements.push(endorsement);
    }
  }
  /** Whether `added` brings an origin that the claim and `earlier` do not have. */
  const compare = (claim: Line, earlier: readonly Line[], added: readonly Line[]) => {
    const known = [claim, ...earlier].map(originsOf);
    const news = added.map(originsOf);
    const have = new Set(known.flatMap(({ roots }) => [...roots.keys()]));
    const fresh = news.flatMap(({ roots }) =>
      [...roots].flatMap(([root, record]) => (have.has(root) ? [] : [record])),
    );
    const sure = known.every((o) => o.sure);
    return { yes: sure && fresh.length > 0, fresh, sure: sure && news.every((o) => o.sure) };
  };
  for (const [key, { place, endorsements, unread }] of claims) {
    const inside = endorsements.filter((e) => isWithin(e.when, window) === 'yes');
    const edge = endorsements.filter((e) => isWithin(e.when, window) === 'unsure');
    if (inside.length === 0 && edge.length === 0 && !unread) continue;
    const claim = lines.get(place);
    const cited = [...inside, ...edge].map((e) => citeLine('endorsement', e));
    if (!claim) {
      tally.add('undecided', { key, place, miss: 'line-missing', cited });
      continue;
    }
    if (stands(ctx, claim).answer === 'no') continue;
    cited.unshift(citeLine('claim', claim));
    if (unread) {
      tally.add('undecided', { key, place, miss: 'line-missing', cited });
      continue;
    }
    // What the times leave open is tried both ways, and settled only when both agree.
    const by = (answer: Answer) =>
      endorsements.filter((e) => {
        const early = isWithin(e.when, { since: -Infinity, until: window.since });
        return early === 'yes' || early === answer;
      });
    const least = compare(claim, by('unsure'), inside);
    const most = compare(claim, by('yes'), [...inside, ...edge]);
    const doubts = [claim, ...endorsements].flatMap((line) => stands(ctx, line).miss ?? []);
    if (doubts.length > 0 || inside.length === 0 || least.yes !== most.yes) {
      const miss = doubts.includes('line-missing') ? 'line-missing' : 'time-unknown';
      tally.add('undecided', { key, place, miss, cited });
    } else if (least.yes) {
      tally.add('counted', { key, place, cited: [...cited, ...least.fresh] });
    } else {
      tally.add('missed', {
        key,
        place,
        miss: least.sure ? 'same-origin' : 'origin-unknown',
        cited,
      });
    }
  }
  return tally.value('reinforced', reasons);
}

// ---- settled ----

/** Disputed lines whose dispute ended in the window, of those disputed at some time in it. */
function settled(ctx: Context): Value {
  const { window, lines, edges } = ctx;
  const { blocked, reasons } = cover(ctx, ['lines', 'links'], ['writes']);
  if (blocked) return unavailable('settled', blocked);
  const tally = new Tally();
  const disputed = new Map<string, { place: PlaceRef; disputes: Line[]; unread: boolean }>();
  for (const { from, to } of edges.between('contradicts')) {
    const dispute = lines.get(from);
    const entry = disputed.get(placeKey(to)) ?? { place: to, disputes: [], unread: false };
    disputed.set(placeKey(to), entry);
    if (dispute) entry.disputes.push(dispute);
    else entry.unread = true;
  }
  const upTo = { since: -Infinity, until: window.until };
  for (const [key, { place, disputes, unread }] of disputed) {
    const begun = disputes.filter(({ when }) => isWithin(when, upTo) !== 'no');
    if (begun.length === 0 && !unread) continue;
    const target = lines.get(place);
    if (!target) {
      const known = begun.map((dispute) => citeLine('dispute', dispute));
      tally.add('undecided', { key, place, miss: 'line-missing', cited: known });
      continue;
    }
    const cited = new Map<string, Cited>();
    const outcomes = new Set<'open' | 'settled' | 'unsure' | 'missing'>(unread ? ['missing'] : []);
    for (const dispute of begun) {
      // A dispute ends when a later line replaces the disputed line or the dispute.
      const ends = [...replacementsOf(ctx, dispute), ...replacementsOf(ctx, target)].filter(
        ({ holds }) => holds !== 'no',
      );
      const how = ends.map(({ line, when, holds }) => {
        if (!line) return 'missing';
        const after = precedes(dispute, line);
        const early = isWithin(when, { since: -Infinity, until: window.since });
        // The line was replaced before anyone disputed it, or the dispute ended before
        // the window: either way nothing was open in it.
        if (after === 'no' || early === 'yes') return 'over';
        if (after === 'unsure' || early === 'unsure') return 'unsure';
        return holds === 'yes' ? 'settled' : 'late';
      });
      if (how.includes('over')) continue;
      cited.set(dispute.key, citeLine('dispute', dispute));
      for (const { line } of ends) if (line) cited.set(line.key, citeLine('replacement', line));
      if (how.includes('missing')) outcomes.add('missing');
      else if (how.includes('unsure') || isWithin(dispute.when, upTo) === 'unsure') {
        outcomes.add('unsure');
      }
      // One end is enough. Another that may have come after the window changes nothing.
      else if (how.includes('settled')) outcomes.add('settled');
      else outcomes.add(how.length > 0 ? 'unsure' : 'open');
    }
    if (outcomes.size === 0) continue;
    const item = { key, place, cited: [citeLine('disputed', target), ...cited.values()] };
    if (outcomes.has('open')) tally.add('missed', { ...item, miss: 'open' });
    else if (outcomes.has('missing')) tally.add('undecided', { ...item, miss: 'line-missing' });
    else if (outcomes.has('unsure')) tally.add('undecided', { ...item, miss: 'time-unknown' });
    else tally.add('counted', item);
  }
  return tally.value('settled', reasons);
}

// ---- connected ----

interface Relationship {
  from: NoteRef;
  to: NoteRef;
}

function relationshipOf(edge: GraphEdge, can: Context['can']): Relationship | undefined {
  const { from, to } = edge;
  if (edge.kind !== 'relation' || edge.name === undefined || NOT_RELATIONSHIPS.has(edge.name)) {
    return undefined;
  }
  if (to.vault === undefined || to.note === undefined) return undefined;
  if (
    !can(from.vault) ||
    !can(to.vault) ||
    noteKey(from) === noteKey({ vault: to.vault, note: to.note })
  ) {
    return undefined;
  }
  return { from: noteOf(from), to: { vault: to.vault, note: to.note } };
}

function pairKey({ from, to }: Relationship): string {
  return [noteKey(from), noteKey(to)].sort().join('\u0001');
}

/** Pairs of notes joined since the baseline, by a write that had been served the other note. */
function connected(ctx: Context): Value {
  const { input, window, can, lines, edges } = ctx;
  const { blocked, reasons } = cover(ctx, ['relations', 'lines', 'links'], ['writes']);
  const { baseline, relations } = input;
  const stop: Reason[] = [...(blocked ?? [])];
  if (baseline.state === 'unread') {
    stop.push({ kind: 'unread', feed: 'baseline', why: baseline.why });
  } else {
    const at = timeOf(baseline.at);
    // A pair missing from a cut reading may not be new.
    for (const gap of baseline.gaps ?? []) stop.push({ kind: 'gap', feed: 'baseline', gap });
    if (at === undefined || at >= window.until) stop.push({ kind: 'outside', feed: 'baseline' });
    else if (at < window.since) stop.push({ kind: 'baseline-early' });
    else if (relations.state === 'read' && at >= (timeOf(relations.at) ?? Infinity)) {
      stop.push({ kind: 'baseline-late' });
    } else if (at > window.since)
      reasons.push({ kind: 'starts', feed: 'baseline', at: baseline.at });
  }
  if (relations.state === 'read' && (timeOf(relations.at) ?? 0) > window.until) {
    stop.push({ kind: 'relations-late' });
  }
  if (stop.length > 0 || baseline.state !== 'read' || relations.state !== 'read') {
    return unavailable('connected', stop);
  }
  const covered = new Set(baseline.vaults);
  const old = new Set<string>();
  for (const edge of baseline.records) {
    const pair = relationshipOf(edge, can);
    if (pair) old.add(pairKey(pair));
  }
  const fresh = new Map<string, Relationship[]>();
  for (const edge of relations.records) {
    const pair = relationshipOf(edge, can);
    if (!pair || old.has(pairKey(pair))) continue;
    fresh.set(pairKey(pair), [...(fresh.get(pairKey(pair)) ?? []), pair]);
  }
  const tally = new Tally();
  const { since } = window;
  const from = Math.max(since, timeOf(baseline.at) ?? since);
  const to = Math.min(window.until, timeOf(relations.at) ?? window.until);
  for (const [key, pairs] of fresh) {
    const [first] = pairs;
    if (!first) continue;
    const ends: Cited[] = [
      { kind: 'place', role: 'from', ...first.from },
      { kind: 'place', role: 'to', ...first.to },
    ];
    const item = { key, place: first.from, other: first.to };
    if (!covered.has(first.from.vault) || !covered.has(first.to.vault)) {
      tally.add('undecided', { ...item, miss: 'not-in-baseline', cited: ends });
      continue;
    }
    const writers = pairs.flatMap((pair) =>
      lines
        .of(pair.from)
        .filter((l) => l.session !== undefined && edges.served(l).has(noteKey(pair.to))),
    );
    const made = writers.map((l) => isWithin(l.when, { since: from, until: to }));
    const answer = anyOf(made);
    const cited = [
      ...ends,
      ...writers.filter((_, i) => made[i] !== 'no').map((l) => citeLine('write', l)),
    ];
    if (answer === 'yes') tally.add('counted', { ...item, cited });
    else if (answer === 'unsure') tally.add('undecided', { ...item, miss: 'time-unknown', cited });
    else tally.add('missed', { ...item, miss: 'no-write', cited });
  }
  return tally.value('connected', reasons);
}

// ---- transferred ----

/** Notes one agent wrote and another cited or acted on, of those it was served or used. */
function transferred(ctx: Context): Value {
  const { input, window, can } = ctx;
  const { blocked, reasons } = cover(ctx, ['crossAgent']);
  if (blocked || input.crossAgent?.state !== 'read')
    return unavailable('transferred', blocked ?? []);
  const tally = new Tally();
  // The same use reported again, by a retry or under another time, is one record.
  const uses = new Set<string>();
  for (const { from, to, t, source, destination, strength } of input.crossAgent.records) {
    if (from === to || !can(source.vault) || (destination && !can(destination.vault))) continue;
    const time = timeOf(t);
    if (time === undefined || isWithin({ from: time, to: time }, window) !== 'yes') continue;
    const key = noteKey(source);
    const place = noteOf(source);
    const memory: Cited = { kind: 'place', role: 'memory', ...source };
    if (strength === 'read' || !destination) {
      tally.add('missed', { key, place, miss: 'only-read', cited: [memory] });
      continue;
    }
    const use = `${placeKey(source)}\u0001${placeKey(destination)}`;
    if (uses.has(use)) continue;
    uses.add(use);
    const used: Cited = { kind: 'place', role: 'used-in', ...destination, t };
    tally.add('counted', { key, place, cited: [memory, used] });
  }
  return tally.value('transferred', reasons);
}

// ---- avoided ----

/** Reuses: each memory once for each session that used it. */
function reuses(value: Value, lines: Lines): number {
  if (value.state === 'unavailable' || value.id !== 'reused') return 0;
  let count = 0;
  for (const { cited } of value.counted) {
    const sessions = new Set<string>();
    for (const record of cited) {
      if (record.kind !== 'place' || record.role !== 'used-in') continue;
      const session = lines.get(record)?.session;
      if (session !== undefined) sessions.add(session);
    }
    count += sessions.size;
  }
  return count;
}

/** Never measured: an estimate from people's word or a checked comparison, or nothing. */
function avoided(ctx: Context, reuse: Value): Value {
  const { input, window, can, lines } = ctx;
  const { confirmations, counterfactual } = input;
  const why: Reason[] = [];
  if (confirmations) {
    const { blocked, reasons } = cover(ctx, ['confirmations']);
    const items = new Map<string, Item>();
    if (!blocked && confirmations.state === 'read') {
      for (const { by, t, session, memory } of confirmations.records) {
        const time = timeOf(t);
        if (!isPerson(by) || !can(memory.vault) || time === undefined) continue;
        if (isWithin({ from: time, to: time }, window) !== 'yes') continue;
        const key = `${noteKey(memory)}\u0000${session}`;
        const known = items.get(key)?.cited ?? [];
        // One person's word, given twice, is one record.
        if (known.some((c) => c.kind === 'confirmation' && c.by === by)) continue;
        const cited: Cited[] = [...known, { kind: 'confirmation', by, session, t }];
        items.set(key, { key, place: noteOf(memory), cited });
      }
    }
    if (items.size > 0) {
      return {
        id: 'avoided',
        state: 'estimate',
        basis: 'confirmed',
        low: items.size,
        high: items.size,
        counted: [...items.values()],
        reasons,
      };
    }
    why.push(...(blocked ?? reasons));
  }
  if (!counterfactual) return unavailable('avoided', [...why, { kind: 'no-basis' }]);
  const { perReuse, sessions, validated } = counterfactual;
  if (!validated) return unavailable('avoided', [...why, { kind: 'not-validated' }]);
  const { low, high } = perReuse;
  if (!(Number.isFinite(sessions) && sessions > 0 && low >= 0 && low <= high && high <= 1)) {
    return unavailable('avoided', [...why, { kind: 'bad-study' }]);
  }
  if (reuse.state === 'unavailable') return unavailable('avoided', [...why, ...reuse.reasons]);
  const count = reuses(reuse, lines);
  return {
    id: 'avoided',
    state: 'estimate',
    basis: 'counterfactual',
    low: Math.floor(count * low),
    high: Math.ceil(count * high),
    counted: reuse.state === 'estimate' ? [] : reuse.counted,
    study: counterfactual,
    reasons: reuse.reasons,
  };
}

const IDS: readonly ValueId[] = [
  'recalled',
  'reused',
  'reinforced',
  'settled',
  'connected',
  'transferred',
  'avoided',
];

/** What the records say memory was worth in the window, value by value. Pure. */
export function measureValue(input: ValueInput, onlyRecallAndCitations = false): ValueReport {
  const since = timeOf(input.window.since);
  const until = timeOf(input.window.until);
  if (since === undefined || until === undefined || since >= until) {
    return {
      window: input.window,
      values: (onlyRecallAndCitations ? IDS.slice(0, 2) : IDS).map((id) =>
        unavailable(id, [{ kind: 'window' }]),
      ),
    };
  }
  const ctx: Context = {
    input,
    window: { since, until },
    can: reads(input),
    lines: linesOf(input),
    edges: edgesOf(input),
  };
  const reuse = reused(ctx);
  if (onlyRecallAndCitations) return { window: input.window, values: [recalled(ctx), reuse] };
  return {
    window: input.window,
    values: [
      recalled(ctx),
      reuse,
      reinforced(ctx),
      settled(ctx),
      connected(ctx),
      transferred(ctx),
      avoided(ctx, reuse),
    ],
  };
}
