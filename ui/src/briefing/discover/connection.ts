// The day's unexpected link: a line of the last two weeks and an older one of another
// note, with a route of links between them that the notes themselves hold. `../bridges`
// ranks the pairs; this file gives it what it asks for, picks the lines that carry the
// links, and looks at everything again before it is shown.
//
// Read-only: `graph`, `links` and `read`, as the person who is signed in. A listing that is
// not whole, a refusal, a failed call or a route that rests on nothing: no connection.

import type { ApiClient } from '../../api/client';
import type {
  Graph,
  GraphEdge,
  GraphNote,
  Link,
  LinksArgs,
  NoteLoc,
  ObsLine,
  Provenance,
} from '../../api/generated';
import type { JourneyEdge, NotePlace, Suggestion } from '../../atlas/discovery';
import { noteKey } from '../../atlas/layout';
import type { LoadedVault } from '../../atlas/model';
import { isSuperseded, parseLine, standing, textByLine } from '../../provenance';
import { rankBridges, type Bridge, type BridgeInput, type BridgeNote } from '../bridges';
import type { Loaded } from '../load';
import type { LineRef } from '../memory';
import { RECENT_DAYS, isCut, linesOf, refusalOf, type LineAt } from '../rediscovery/candidates';
import { daysBetween } from '../rediscovery/day';
import { excludesPath, excludesText } from '../rediscovery/exclusions';
import { sayingOf } from '../themes/words';
import { addDays, daysOf, isDay } from '../time';
import { isLeftOut, type LeftOut } from './leave-out';

/** The least a pair must score in `../bridges`: a shared citation, or a chain nothing weakens. */
export const GOOD = 4;
/** Notes of recent work to start from, the newest first. Each costs a call. */
export const STARTS = 5;
/** Pairs looked at again before the panel stays silent. */
export const TRIES = 3;
/** Pages of the vault's list, and of one note's links. More than that is not a whole list. */
const PAGES = 10;
/** The share of their words from which two lines say the same. */
const ALIKE = 2 / 3;

/** A line as the server gave it a moment ago. */
export interface Passage {
  vault: string;
  note: string;
  title: string;
  /** The line id. */
  line: string;
  words: string;
  /** The day it was written down. */
  written: string;
  record: ObsLine;
}

export interface Connection {
  current: Passage;
  older: Passage;
  /** The note the route goes through. Both cite it, or the route leads on from it. */
  via: { note: string; title: string; cited: boolean };
  /** Why the older line may matter now, from facts of the notes. */
  reason: string;
  uncertainty: string;
  /** Days between the two writings. */
  daysApart: number;
  score: number;
  /** The same for the journey (`../../atlas/discovery`). */
  suggestion: Suggestion;
  /** The checksum of each note of the route when it was looked at, by `noteKey`. */
  checksums: ReadonlyMap<string, string>;
  /** The vault as listed then, for the small map. What is left out is not in it. */
  vault: LoadedVault;
}

export interface Ask {
  /** The day to look from: today, or the cutoff of a view of an earlier day. */
  day: string;
  /** Whether that is an earlier day than the reader's. */
  past?: boolean;
  leftOut: LeftOut;
  /** Whether the person's choices let this older line be offered. */
  offers: (ref: LineRef) => boolean;
  signal?: AbortSignal;
  /** Told the id of a line that is disputed by now, as soon as a list of links says so. */
  onDisputed?: (line: string) => void;
}

const refOf = ({ note, id }: LineAt): LineRef => ({ note, line: id });
const keyOf = (note: string, line: string | undefined) => `${note}\n${line ?? ''}`;
const at = ({ note, id }: LineAt) => keyOf(note, id);

/** Whether a line was written down on a day that is known, and by `day`. */
function knownBy({ written }: ObsLine, day: string): boolean {
  return written !== undefined && isDay(written) && written <= day;
}

/** Whether a line was written down after `day`. One without a day is not known to be. */
export function isLater({ written }: ObsLine, day: string): boolean {
  return (daysOf(written ?? '')?.first ?? '') > day;
}

/** Whether a line holds on `day`, as the Inspector says it. */
function holds(at: LineAt, day: string): boolean {
  const { state } = standing(at.record, day, { raw: at.raw });
  return state === 'current' || state === 'undated';
}

/** Whether a dispute is settled: its line was replaced, or applies no more. */
export function isOver(at: LineAt, day: string): boolean {
  return ['replaced', 'ended'].includes(standing(at.record, day, at).state);
}

/**
 * The ids of the lines an open contradiction disputes, whichever note it is in. One that
 * was written after `day` counts: an earlier day's view must not offer what is disputed.
 */
function disputedIds(lines: readonly LineAt[], day: string): Set<string> {
  return new Set(
    lines
      .filter((at) => !isOver(at, day))
      .flatMap(({ record }) =>
        record.pointers.flatMap((p) => (p.type === 'contradicts' ? [p.line_id] : [])),
      ),
  );
}

/** The rules for the lines of a route, held against the reading and against the last look alike. */
interface Fit {
  recent: (at: LineAt) => boolean;
  old: (at: LineAt) => boolean;
  /** A line of the note between, that names the older one: it has to hold, and is not offered. */
  carries: (at: LineAt) => boolean;
}

function fitsOf(loaded: Loaded, { day, leftOut, offers }: Ask): Fit {
  const disputed = disputedIds(linesOf(loaded), day);
  const usable = (at: LineAt) =>
    knownBy(at.record, day) && !isLeftOut(at, leftOut) && !disputed.has(at.id);
  const since = addDays(day, -RECENT_DAYS);
  return {
    // `refusalOf` is the daily memory's rule for an older line: stated, a claim, in effect,
    // replaced by none, with something to open. A line of this week meets all but the age.
    recent: (at) =>
      usable(at) &&
      (at.record.written ?? '') >= since &&
      refusalOf(at, day, leftOut.rules) === 'too recent' &&
      at.record.anchors.every(({ drift }) => drift === 'none' || drift === 'unresolved'),
    old: (at) => usable(at) && refusalOf(at, day, leftOut.rules) === undefined && offers(refOf(at)),
    carries: (at) => usable(at) && !isSuperseded(at.record) && holds(at, day),
  };
}

const newestFirst = (a: LineAt, b: LineAt) =>
  (b.record.written ?? '').localeCompare(a.record.written ?? '') ||
  (a.note < b.note ? -1 : a.note > b.note ? 1 : 0) ||
  a.number - b.number;

/** Whether two lines say the same in most of their words: a repeat, and no discovery. */
function alike(a: LineAt, b: LineAt): boolean {
  const [one, two] = [a, b].map((at) => sayingOf(parseLine(at.raw).body));
  if (!one || !two) return false;
  const shared = [...one].filter((word) => two.has(word)).length;
  return shared >= ALIKE * (one.size + two.size - shared);
}

// ---- what the server is asked ----

const optionsOf = (signal: AbortSignal | undefined) => (signal ? { signal } : {});

/** The vault as listed on the day: every note and source, and the links between them. */
interface Web {
  vault: string;
  titles: Map<string, string>;
  folders: Map<string, GraphNote[]>;
  sources: Array<{ path: string; title: string }>;
  edges: GraphEdge[];
}

/** Every note and link of the vault on `day`, or undefined when the list is not whole. */
export async function listWeb(
  api: ApiClient,
  vault: string,
  ask: Pick<Ask, 'day' | 'signal'>,
): Promise<Web | undefined> {
  const web: Web = { vault, titles: new Map(), folders: new Map(), sources: [], edges: [] };
  let cursor: string | undefined;
  for (let page = 0; page < PAGES; page += 1) {
    const graph: Graph = await api.get(
      'graph',
      { vault, as_of: ask.day, ...(cursor === undefined ? {} : { cursor }) },
      optionsOf(ask.signal),
    );
    if (graph.cut) return undefined;
    for (const one of graph.vaults) {
      if (one.id !== vault) continue;
      const folders = one.folders ?? [];
      const sources = one.sources ?? [];
      const notes = folders.flatMap((folder) => folder.notes);
      if (one.cut || [...folders, ...notes, ...sources].some((part) => part.cut)) return undefined;
      for (const { path, title } of [...notes, ...sources]) web.titles.set(path, title);
      for (const { path, notes: listed } of folders) {
        web.folders.set(path, [...(web.folders.get(path) ?? []), ...listed]);
      }
      web.sources.push(...sources);
    }
    web.edges.push(...graph.edges);
    if (!graph.more) return web;
    if (graph.cursor === undefined) return undefined;
    cursor = graph.cursor;
  }
  return undefined;
}

type NoteLink = Link & { from: NoteLoc; to: NoteLoc };
const isNote = (end: Link['from']): end is NoteLoc => 'note' in end;
const isCutEnd = (end: Link['from']) => 'cut' in end && end.cut;

/** Every link of a note to and from other notes; undefined when the list is not whole. */
async function linksOf(
  api: ApiClient,
  vault: string,
  note: string,
  direction: NonNullable<LinksArgs['direction']>,
  signal: AbortSignal | undefined,
  onPage: (links: readonly NoteLink[]) => void,
): Promise<NoteLink[] | undefined> {
  const links: NoteLink[] = [];
  let cursor: string | undefined;
  for (let page = 0; page < PAGES; page += 1) {
    const answer = await api.call(
      'links',
      {
        vault,
        note,
        kind: ['relation'],
        direction,
        limit: 100,
        verbosity: 'concise',
        ...(cursor === undefined ? {} : { cursor }),
      },
      optionsOf(signal),
    );
    const edges = answer.edges ?? [];
    const whole = edges.flatMap(({ from, to, ...rest }): NoteLink[] =>
      // Paths are compared from here on, and another vault can have the same ones.
      !rest.cut &&
      !isCutEnd(from) &&
      !isCutEnd(to) &&
      isNote(from) &&
      isNote(to) &&
      from.vault === vault &&
      to.vault === vault
        ? [{ ...rest, from, to }]
        : [],
    );
    // Told before anything can make the list as a whole worth nothing.
    onPage(whole);
    if (answer.cut || edges.some((edge) => edge.cut || isCutEnd(edge.from) || isCutEnd(edge.to))) {
      return undefined;
    }
    links.push(...whole);
    if (!answer.more) return links;
    if (answer.cursor === undefined) return undefined;
    cursor = answer.cursor;
  }
  return undefined;
}

/** A line as it is now, with the title its note has now; undefined when it is not there. */
async function readAgain(
  api: ApiClient,
  web: Web,
  at: LineAt,
  signal: AbortSignal | undefined,
): Promise<LineAt | undefined> {
  const read = await api.call(
    'read',
    { vault: web.vault, note: at.note, lines: [at.number, at.number], verbosity: 'detailed' },
    optionsOf(signal),
  );
  if (read.cut || read.truncated || !('note' in read.loc)) return undefined;
  if (read.loc.vault !== web.vault || read.loc.note !== at.note) return undefined;
  const record = read.lines?.find((line) => line.loc.line_id === at.id);
  const raw = textByLine(read).get(at.number);
  const title = web.titles.get(at.note);
  if (!record || raw === undefined || title === undefined || isCut(record)) return undefined;
  return { ...at, record, raw, title };
}

/**
 * The ids of the lines that a contradiction, not known to be over, points at in some links.
 * By the id alone, as in the reading: a copy of the line in another note is disputed with it.
 */
function disputedBy(loaded: Loaded, links: readonly NoteLink[], day: string): string[] {
  const over = new Set(
    linesOf(loaded)
      .filter((at) => isOver(at, day))
      .map((at) => keyOf(at.note, at.id)),
  );
  return links.flatMap(({ name, from, to }) =>
    name === 'contradicts' && to.line_id !== undefined && !over.has(keyOf(from.note, from.line_id))
      ? [to.line_id]
      : [],
  );
}

/**
 * Tells the links that count in a view of the day. In one of an earlier day only those of
 * lines known to be from before count: nothing says when a line was written that is not in
 * the reading, and the graph, which is of that day, has the links of all that were there.
 */
function inView(loaded: Loaded, { day, past = false }: Ask): (link: NoteLink) => boolean {
  const lines = linesOf(loaded);
  const keys = (some: readonly LineAt[]) => new Set(some.map((at) => keyOf(at.note, at.id)));
  const later = keys(lines.filter(({ record }) => isLater(record, day)));
  const known = keys(lines);
  return ({ from }) => {
    const key = keyOf(from.note, from.line_id);
    return !later.has(key) && (!past || known.has(key));
  };
}

/** The links of a note as the server has them now; undefined when the list is not whole. */
type LinksNow = (
  note: string,
  direction: NonNullable<LinksArgs['direction']>,
) => Promise<NoteLink[] | undefined>;

// ---- the pairs ----

/** The name of a link from a line to what it cites. */
const CITES = 'src';

/** The links a route may be made of: what a line cites, or a relation it states. */
const ROUTE = (name: string | undefined) =>
  name === undefined || !['supersedes', 'endorses', 'contradicts'].includes(name);

const edgeOf = ({ name, from, to }: NoteLink): GraphEdge => ({
  ...(name === CITES ? { kind: 'citation' } : { kind: 'relation', ...(name ? { name } : {}) }),
  from: { vault: from.vault, note: from.note },
  to: { vault: to.vault, note: to.note },
});

/** An edge of the graph as a link: to count neighbours and rule out direct ones. */
const linkOf = ({ from, to }: GraphEdge): Link[] =>
  to.vault === undefined || to.note === undefined
    ? []
    : [
        {
          kind: 'relation',
          depth: 1,
          from: { vault: from.vault, note: from.note, checksum: '' },
          to: { vault: to.vault, note: to.note, checksum: '' },
        },
      ];

/** A line that holds the second link of a route, and the older line the route ends at. */
interface End {
  end: LineAt;
  /** The older line itself, that cites the source; or in a chain a line of the note between. */
  carrier: LineAt;
  link: NoteLink;
}

interface Pair extends End {
  bridge: Bridge;
  start: LineAt;
  /** The link from the recent line, the first of the route. */
  first: NoteLink;
  input: BridgeInput;
}

/** Whether the title or the path of a note holds what the rules exclude, or is not known. */
function isHidden(web: Web, path: string, { rules }: LeftOut): boolean {
  const title = web.titles.get(path);
  return title === undefined || excludesPath(rules, path) || excludesText(rules, title);
}

/**
 * The notes as `../bridges` wants them: every one the vault lists, those with a line to
 * offer by that line, any other without a day, so that it counts as a neighbour only.
 */
function notesOf(web: Web, loaded: Loaded, ends: ReadonlyMap<string, LineAt>): BridgeNote[] {
  const checksums = new Map(
    loaded.notes.flatMap(({ path, lines: [line] }) => (line ? [[path, line.loc.checksum]] : [])),
  );
  return [...web.titles].map(([path, title]) => {
    const { record } = ends.get(path) ?? {};
    return record
      ? { title, loc: record.loc, provenance: record.provenance, written: record.written ?? '' }
      : {
          title,
          provenance: null,
          // A note that was not read is itself, and no copy of another.
          loc: { vault: web.vault, note: path, checksum: checksums.get(path) ?? `unread:${path}` },
        };
  });
}

const oldestFirst = (a: LineAt, b: LineAt) => newestFirst(b, a);

/**
 * Where the route of `start` through `own` leads: to each note its oldest line that may be
 * offered and that this very link reaches. What another line of the note cites is no route.
 */
function endsOf(
  start: LineAt,
  own: NoteLink,
  links: readonly NoteLink[],
  lines: ReadonlyMap<string, LineAt>,
  fit: Fit,
): Map<string, End> {
  const old = [...lines.values()].filter((at) => fit.old(at) && !alike(at, start));
  const chain = own.name !== CITES;
  const ends = links.flatMap((link): End[] => {
    const carrier = lines.get(keyOf(link.from.note, link.from.line_id));
    if (!carrier) return [];
    if (!chain) {
      return link.name === CITES && old.includes(carrier) ? [{ end: carrier, carrier, link }] : [];
    }
    if (!ROUTE(link.name) || !fit.carries(carrier)) return [];
    // Where the first link names a line of the note between, that line leads on, or none.
    if ((own.to.line_id ?? carrier.id) !== carrier.id) return [];
    // A link to one line of a note is about that line, whatever else the note has.
    return old
      .filter((at) => at.note === link.to.note && (link.to.line_id ?? at.id) === at.id)
      .map((end) => ({ end, carrier, link }));
  });
  const byNote = new Map<string, End>();
  for (const one of ends.sort((a, b) => oldestFirst(a.end, b.end))) {
    if (one.end.note !== start.note && !byNote.has(one.end.note)) byNote.set(one.end.note, one);
  }
  return byNote;
}

async function pairsOf(
  linksNow: LinksNow,
  loaded: Loaded,
  web: Web,
  fit: Fit,
  ask: Ask,
): Promise<Pair[]> {
  const all = linesOf(loaded);
  const lines = new Map(all.map((at) => [keyOf(at.note, at.id), at]));
  const starts = all.filter(fit.recent).sort(newestFirst);
  const visible = inView(loaded, ask);
  const graphLinks = web.edges.flatMap(linkOf);
  // Two lines can lead through one note: its links are asked for once.
  const asked = new Map<string, Promise<NoteLink[] | undefined>>();
  const linksFrom = (note: string, direction: 'in' | 'out') => {
    const key = `${direction} ${note}`;
    const answer = asked.get(key) ?? linksNow(note, direction);
    asked.set(key, answer);
    return answer;
  };
  const pairs: Pair[] = [];
  for (const note of [...new Set(starts.map((at) => at.note))].slice(0, STARTS)) {
    if (isHidden(web, note, ask.leftOut)) continue;
    const near = await linksNow(note, 'both');
    // Without all its links nobody can say that a pair has no direct one.
    if (!near) continue;
    const links = near.filter(visible);
    for (const start of starts.filter((at) => at.note === note)) {
      // Only what this very line cites or names leads on from its note. A note the person
      // left out is a neighbour like any other, and no step of a route.
      const own = links.filter(
        ({ from, to, name }) =>
          from.note === note &&
          from.line_id === start.id &&
          to.note !== note &&
          ROUTE(name) &&
          !isHidden(web, to.note, ask.leftOut),
      );
      for (const first of own) {
        const next = await linksFrom(first.to.note, first.name === CITES ? 'in' : 'out');
        if (!next) continue;
        const ends = endsOf(start, first, next, lines, fit);
        for (const path of ends.keys()) if (isHidden(web, path, ask.leftOut)) ends.delete(path);
        if (ends.size === 0) continue;
        const shown = new Map([...ends].map(([path, { end }]) => [path, end]));
        const input: BridgeInput = {
          focus: { vault: web.vault, note },
          visible: notesOf(web, loaded, shown.set(note, start)),
          edges: [edgeOf(first), ...[...ends.values()].map(({ link }) => edgeOf(link))],
          links: [...links, ...graphLinks],
        };
        for (const bridge of rankBridges(input).bridges) {
          const end = ends.get(bridge.older.loc.note);
          if (end && bridge.established && bridge.score.total >= GOOD) {
            pairs.push({ ...end, bridge, start, first, input });
          }
        }
      }
    }
  }
  pairs.sort(
    (a, b) =>
      b.bridge.score.total - a.bridge.score.total ||
      newestFirst(a.start, b.start) ||
      oldestFirst(a.end, b.end),
  );
  return pairs;
}

// ---- the last look ----

/** A link of the route with the line that carries it. */
interface Step {
  edge: GraphEdge;
  carrier: LineAt;
}

function passageOf(vault: string, at: LineAt): Passage {
  const { note, title, id, record, raw } = at;
  const words = parseLine(raw).body;
  return { vault, note, title, line: id, words, written: record.written ?? '', record };
}

function journeyEdge(web: Web, { edge, carrier }: Step): JourneyEdge {
  const place = (note: string): NotePlace => ({
    vault: web.vault,
    note,
    title: web.titles.get(note) ?? '',
  });
  const { record, title, raw } = carrier;
  const provenance: Provenance = record.provenance;
  return {
    kind: edge.kind,
    ...(edge.name === undefined ? {} : { name: edge.name }),
    from: place(edge.from.note),
    to: place(edge.to.note ?? ''),
    provenance,
    evidence: [{ loc: record.loc, title, quote: parseLine(raw).body }],
  };
}

/** The vault for the small map: without what the person left out. */
function vaultOf(web: Web, leftOut: LeftOut): LoadedVault {
  const shown = ({ path }: { path: string }) => !isHidden(web, path, leftOut);
  return {
    id: web.vault,
    folders: [...web.folders]
      .map(([path, notes]) => ({ path, notes: notes.filter(shown) }))
      .filter(({ notes }) => notes.length > 0),
    sources: web.sources.filter(shown),
    edges: [],
  };
}

/** What a last look came to: a connection, or the lines that no longer stand. */
type Look = { connection: Connection } | { gone: LineAt[] };

const sameLink = (a: NoteLink, b: NoteLink) =>
  [a, b]
    .map(({ name, from, to }) =>
      JSON.stringify([name, from.note, from.line_id, to.note, to.line_id]),
    )
    .every((key, _, [first]) => key === first);

async function look(
  api: ApiClient,
  linksNow: LinksNow,
  against: ReadonlySet<string>,
  loaded: Loaded,
  web: Web,
  fit: Fit,
  { bridge, start, first: own, end, carrier, link, input }: Pair,
  ask: Ask,
): Promise<Look> {
  const { established } = bridge;
  const nothing: Look = { gone: [] };
  if (!established) return nothing;
  const { signal, leftOut } = ask;
  const via = established.via.note;
  const chain = established.kind === 'chain';

  // What the server says now: of the lines, and of every link of the notes on the route. A
  // dispute, a direct link or a route that is gone shows only there, and in no line's words.
  const places = [start, end, carrier];
  const reads = places.map((place) => readAgain(api, web, place, signal));
  const listings = [start.note, end.note, via].map((note) => linksNow(note, 'both'));
  // When one fails, what the others say of a dispute is still waited for.
  await Promise.allSettled([...reads, ...listings]);
  const [now, lists] = await Promise.all([Promise.all(reads), Promise.all(listings)]);
  const links = lists.flatMap((list) => list ?? []);
  const disputed = places.filter(({ id }) => against.has(id));
  const [current, old, between] = now;
  const gone = [
    ...(current && fit.recent(current) ? [] : [start]),
    ...(old && fit.old(old) ? [] : [end]),
    ...(between && (!chain || fit.carries(between)) ? [] : [carrier]),
    ...disputed,
  ];
  if (!current || !old || !between || gone.length > 0) return { gone };
  // Each link has to be in the list of the note that has its line, as that note was when the
  // line was read: the other lists can be from before an edit.
  const [ofStart, ofEnd, ofVia] = lists;
  const holds = (list: NoteLink[] | undefined, wanted: NoteLink, { record }: LineAt) =>
    list?.some((one) => sameLink(one, wanted) && one.from.checksum === record.loc.checksum) ===
    true;
  if (lists.includes(undefined)) return nothing;
  if (!holds(ofStart, own, current) || !holds(chain ? ofVia : ofEnd, link, between)) {
    return nothing;
  }

  // Ranked once more, by the lines that were chosen: the reason names their days.
  const chosen = (at: LineAt): BridgeNote => ({
    title: at.title,
    loc: at.record.loc,
    provenance: at.record.provenance,
    written: at.record.written ?? '',
  });
  const final = rankBridges({
    ...input,
    links: [...links.filter(inView(loaded, ask)), ...web.edges.flatMap(linkOf)],
    visible: input.visible.map((note) =>
      note.loc.note === current.note
        ? chosen(current)
        : note.loc.note === old.note
          ? chosen(old)
          : note,
    ),
  }).bridges.find(({ older: { loc } }) => loc.note === old.note);
  const path = final?.established;
  if (!path || final.score.total < GOOD || path.via.note !== via) return nothing;

  const [first, second] = path.edges;
  const steps: Step[] = [
    { edge: first, carrier: current },
    { edge: second, carrier: between },
  ];
  const [a, b] = [passageOf(web.vault, current), passageOf(web.vault, old)];
  const { whyNow: reason, uncertainty } = final.inference;
  const dated = (passage: Passage) => ({
    loc: passage.record.loc,
    title: passage.title,
    date: passage.written,
    dateOf: 'written' as const,
    text: passage.words,
  });
  const connection: Connection = {
    current: a,
    older: b,
    via: { note: via, title: web.titles.get(via) ?? '', cited: !chain },
    reason,
    uncertainty,
    daysApart: daysBetween(b.written, a.written),
    score: final.score.total,
    vault: vaultOf(web, leftOut),
    checksums: new Map(
      [current, old, between].map((at) => [noteKey(web.vault, at.note), at.record.loc.checksum]),
    ),
    suggestion: {
      id: JSON.stringify([web.vault, a.note, a.line, b.note, b.line]),
      from: dated(a),
      to: dated(b),
      edges: steps.map((step) => journeyEdge(web, step)),
      explanation: reason,
      uncertainty: { level: chain ? 'high' : 'medium', reason: uncertainty },
    },
  };
  return { connection };
}

/**
 * The best connection of a reading that still stands. Most often there is none, and nothing
 * takes its place. Rejects when a call fails or is aborted.
 */
export async function findConnection(
  api: ApiClient,
  loaded: Loaded,
  ask: Ask,
): Promise<Connection | undefined> {
  const lines = linesOf(loaded);
  const rough = fitsOf(loaded, ask);
  // Without both ends in the reading there is nothing to ask the server for.
  if (!lines.some(rough.recent) || !lines.some(rough.old)) return undefined;
  const web = await listWeb(api, loaded.scope.vault, ask);
  if (!web) return undefined;
  const known: Ask = { ...ask, leftOut: { ...ask.leftOut, places: web.titles } };
  const fit = fitsOf(loaded, known);
  const gone = new Set<string>();
  const tried = new Set<string>();
  // Whatever list a dispute turns up in, it counts: also one that rules a pair out early.
  const against = new Set<string>();
  const linksNow: LinksNow = (note, direction) =>
    linksOf(api, web.vault, note, direction, ask.signal, (links) => {
      for (const line of disputedBy(loaded, links, ask.day)) {
        against.add(line);
        ask.onDisputed?.(line);
      }
    });
  for (const pair of await pairsOf(linksNow, loaded, web, fit, known)) {
    // A line that did not stand takes every pair with it, and no other's turn.
    if ([pair.start, pair.end, pair.carrier].some((place) => gone.has(at(place)))) continue;
    // Two links that say the same give one route twice.
    const route = JSON.stringify([at(pair.start), at(pair.end), pair.bridge.established?.via.note]);
    if (tried.has(route)) continue;
    if (tried.size === TRIES) break;
    tried.add(route);
    const seen = await look(api, linksNow, against, loaded, web, fit, pair, known);
    if ('connection' in seen) return seen.connection;
    for (const place of seen.gone) gone.add(at(place));
  }
  return undefined;
}
