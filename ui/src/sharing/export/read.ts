// The reading behind an export: the notes of the recap's projects at both ends of the
// period, listed again each time with the access the viewer has at that moment, and held
// against the viewer's exclusions. It only reads (`GET /api/session`, `GET /api/graph`, and
// `read` for exclusions or a selected handoff note). An incomplete listing makes nothing.
// Only a text handoff keeps observations from the selected note, checked on the very same spans.

import type { ApiClient } from '../../api/client';
import type {
  GraphEdge,
  GraphNote,
  NoteLoc,
  ReadArgs,
  ReadResult,
  Session,
} from '../../api/generated';
import {
  excludesCategory,
  excludesPath,
  excludesTarget,
  excludesText,
  type Rules,
} from '../../briefing/rediscovery/exclusions';
import { inScope, type Scope } from '../../briefing/scope';
import { draftOf, type Draft } from './handoff-text';
import {
  accessKey,
  callerKey,
  isSource,
  isVisible,
  noteKey,
  type Listing,
  type ShareReading,
} from './selection';

/** The two days a reading is for, `YYYY-MM-DD`. */
export interface Ends {
  before: string;
  after: string;
}

export interface ReadShare {
  /**
   * `onSession` hears each session the server answers with at once, also if the rest fails.
   * The first one that is not of `viewer` ends the reading: nothing is listed or read as
   * somebody else, in whose trace it could stand.
   */
  (
    ends: Ends,
    rules: Rules,
    viewer: Session,
    signal: AbortSignal,
    onSession?: (session: Session) => void,
    /** Only for a private text handoff. The key must occur in the fresh listing. */
    handoffKey?: string,
  ): Promise<ShareReading & { draft?: Draft }>;
  /** Which projects it lists. Another one ends an open export. */
  readonly projects: string;
}

/** What one reading may ask for. What lies beyond it never counts. */
export interface Budget {
  /** Pages of 200 notes for one project on one day. */
  pages: number;
  /** Notes whose text is looked through for what is excluded. */
  texts: number;
  /** Spans of 400 lines of one of them. */
  spans: number;
}
const BUDGET: Budget = { pages: 50, texts: 400, spans: 5 };
/** Texts asked for at once. */
const IN_FLIGHT = 4;

type Reader = Pick<ApiClient, 'get' | 'session' | 'call'>;

/** A listing, and what its notes cite or link to: by `noteKey`, the keys of notes and sources. */
interface Raw extends Omit<Listing, 'excluded' | 'unchecked'> {
  cites: Map<string, { vault: string; note: string }[]>;
  /** The title of every note and source the lists named, by `noteKey`. */
  titles: Map<string, string>;
}

export function shareReader(
  api: Reader,
  scopes: readonly Scope[],
  budget: Budget = BUDGET,
): ReadShare {
  const read = async (
    ...[ends, rules, viewer, signal, onSession, handoffKey]: Parameters<ReadShare>
  ) => {
    const ask = async () => {
      const answer = await api.session({ signal });
      signal.throwIfAborted();
      onSession?.(answer);
      if (callerKey(answer) !== callerKey(viewer)) throw new Error('Not the viewer’s session.');
      return answer;
    };
    const session = await ask();
    // A project out of reach is not asked for, and not mentioned.
    const mine = scopes.filter((scope) => session.vaults.read.includes(scope.vault));
    let read: Omit<ShareReading, 'session'>;
    const spans: ReadResult[] = [];
    let selected: GraphNote | undefined;
    try {
      const before = await list(api, mine, ends.before, budget.pages, signal);
      const after = await list(api, mine, ends.after, budget.pages, signal);
      if (
        handoffKey &&
        before.complete &&
        after.complete &&
        !session.cut &&
        !session.caller.cut &&
        !session.vaults.cut &&
        accessKey(session) === accessKey(viewer)
      ) {
        selected = after.notes.find(
          (n) => noteKey(n.vault, n.path) === handoffKey && !n.cut && !isSource(n) && isVisible(n),
        );
      }
      const judged = await judge(
        api,
        [before, after],
        rules,
        budget,
        signal,
        selected && handoffKey ? { key: handoffKey, spans } : undefined,
      );
      const listing = ({ day, notes, complete }: Raw): Listing => ({
        ...{ day, notes, complete },
        ...judged,
      });
      read = { before: listing(before), after: listing(after) };
    } catch (error) {
      // A project that went out of reach on the way is refused. Then the news is the reach.
      signal.throwIfAborted();
      const now = await ask();
      if (accessKey(now) === accessKey(session)) throw error;
      return { session: now, before: nothing(ends.before), after: nothing(ends.after) };
    }
    const now = await ask();
    // The lists belong to one viewer and one reach, or to nobody.
    const steady = accessKey(now) === accessKey(session);
    const held = (listing: Listing) => ({ ...listing, complete: listing.complete && steady });
    const draft =
      steady &&
      selected &&
      handoffKey &&
      !read.after.excluded.has(handoffKey) &&
      !read.after.unchecked.has(handoffKey)
        ? draftOf(selected, ends.after, spans, rules)
        : undefined;
    return {
      session: now,
      before: held(read.before),
      after: held(read.after),
      ...(draft ? { draft } : {}),
    };
  };
  const names = scopes.map(({ vault, folder }) => JSON.stringify([vault, folder]));
  return Object.assign(read, { projects: JSON.stringify([...new Set(names)].sort()) });
}

const nothing = (day: string): Listing => ({
  ...{ day, notes: [], complete: false },
  ...{ excluded: new Set<string>(), unchecked: new Set<string>() },
});

async function list(
  api: Reader,
  scopes: readonly Scope[],
  day: string,
  pages: number,
  signal: AbortSignal,
): Promise<Raw> {
  const notes = new Map<string, GraphNote>();
  const cites: Raw['cites'] = new Map();
  const titles: Raw['titles'] = new Map();
  let complete = true;
  /** Two lists that call one note differently leave open which words are in its title. */
  const name = (key: string, title: string) => {
    if ((titles.get(key) ?? title) !== title) complete = false;
    titles.set(key, title);
  };
  const cite = ({ kind, from, to, cut }: GraphEdge) => {
    if (kind === 'anchor') return;
    if (cut || from.cut || to.cut || to.vault === undefined || to.note === undefined) {
      complete = false;
      return;
    }
    const key = noteKey(from.vault, from.note);
    cites.set(key, [...(cites.get(key) ?? []), { vault: to.vault, note: to.note }]);
  };
  for (const scope of scopes) {
    const { vault, folder } = scope;
    const own = new Set<string>();
    const cursors = new Set<string>();
    let total: number | undefined;
    let cursor: string | undefined;
    for (let page = 0; ; page += 1) {
      if (page === pages) {
        complete = false;
        break;
      }
      const graph = await api.get(
        'graph',
        {
          vault,
          as_of: day,
          ...(folder === null ? {} : { folder }),
          ...(cursor === undefined ? {} : { cursor }),
        },
        { signal },
      );
      const listing = graph.vaults[0];
      if (graph.cut || graph.resolved?.date !== day || listing?.id !== vault || listing.cut) {
        complete = false;
        break;
      }
      total ??= listing.notes;
      if (listing.notes !== total) complete = false;
      for (const source of listing.sources ?? []) {
        if (source.cut) complete = false;
        name(noteKey(vault, source.path), source.title);
      }
      for (const group of listing.folders ?? []) {
        if (group.cut) complete = false;
        for (const note of group.notes) {
          if (!inScope(scope, note.vault, note.path)) {
            complete = false;
            continue;
          }
          const key = noteKey(vault, note.path);
          // Two projects can share notes: a vault, and a folder of it. They must agree.
          const known = notes.get(key);
          if (known && JSON.stringify(known) !== JSON.stringify(note)) complete = false;
          own.add(note.path);
          notes.set(key, note);
          name(key, note.title);
        }
      }
      graph.edges.forEach(cite);
      if (!graph.more) break;
      if (graph.cursor === undefined || cursors.has(graph.cursor)) {
        complete = false;
        break;
      }
      cursors.add(graph.cursor);
      cursor = graph.cursor;
    }
    if (own.size !== total) complete = false;
  }
  return { day, notes: [...notes.values()], complete, cites, titles };
}

/**
 * Which notes the exclusions leave out, at either end. A note goes as a whole for its path,
 * its title, a category, what it cites or links to, or a word or a link in its text. The
 * graph has no link that leads nowhere, such as one to a source since removed, so the text is
 * asked too. One that could not be looked through is `unchecked`, and does not count either.
 */
async function judge(
  api: Reader,
  listings: readonly Raw[],
  rules: Rules,
  budget: Budget,
  signal: AbortSignal,
  collect?: { key: string; spans: ReadResult[] },
): Promise<Pick<Listing, 'excluded' | 'unchecked'>> {
  const excluded = new Set<string>();
  const unchecked = new Set<string>();
  const wordy = rules.words.length > 0;
  const deep = wordy || rules.notes.size > 0 || rules.folders.length > 0;
  const open = new Map<string, GraphNote>();
  const named = namesOf(listings);
  for (const { notes, cites, titles } of listings) {
    // A title nobody told may hold an excluded word.
    const citesExcluded = (at: { vault: string; note: string }) => {
      if (excludesPath(rules, at.note)) return true;
      const title = titles.get(noteKey(at.vault, at.note));
      return wordy && (title === undefined || excludesText(rules, title));
    };
    for (const note of notes) {
      const key = noteKey(note.vault, note.path);
      if (
        excludesPath(rules, note.path) ||
        excludesText(rules, note.title) ||
        note.categories.some((category) => excludesCategory(rules, category)) ||
        (cites.get(key) ?? []).some(citesExcluded)
      )
        excluded.add(key);
      else if ((deep || collect?.key === key) && isVisible(note) && !isSource(note))
        open.set(key, note);
    }
  }
  // The first that fails ends the reading, and with it whatever the others still ask for.
  const failed = new AbortController();
  const stop = () => {
    failed.abort();
  };
  signal.addEventListener('abort', stop, { once: true });
  const waiting = [...open].filter(([key]) => !excluded.has(key));
  for (const [key] of waiting.splice(budget.texts)) unchecked.add(key);
  const worker = async () => {
    for (let next = waiting.shift(); next; next = waiting.shift()) {
      const [key, note] = next;
      const verdict = await lookThrough(
        api,
        note,
        rules,
        deep ? named : undefined,
        budget.spans,
        failed.signal,
        collect?.key === key ? collect.spans : undefined,
      );
      if (verdict === 'excluded') excluded.add(key);
      else if (verdict === 'unchecked') unchecked.add(key);
    }
  };
  const workers = Array.from({ length: IN_FLIGHT }, worker);
  try {
    await Promise.all(workers);
  } finally {
    stop();
    await Promise.allSettled(workers);
    signal.removeEventListener('abort', stop);
  }
  signal.throwIfAborted();
  return { excluded, unchecked };
}

interface Place {
  path: string;
  title: string;
}
type Named = ReadonlyMap<string, readonly Place[]>;
const bare = (path: string) => path.replace(/\.md$/i, '');

/** Every note and source that was listed, by its vault and what a link may call it. */
function namesOf(listings: readonly Raw[]): Named {
  const named = new Map<string, Place[]>();
  for (const { titles } of listings)
    for (const [key, title] of titles) {
      const [vault = '', path = ''] = JSON.parse(key) as string[];
      for (const name of new Set([bare(path), title])) {
        const at = noteKey(vault, name);
        named.set(at, [...(named.get(at) ?? []), { path, title }]);
      }
    }
  return named;
}

const linksOf = (text: string) =>
  [...text.matchAll(/\[\[([^\]#|]+)/g)].map(([, target = '']) => target);

async function lookThrough(
  api: Reader,
  note: GraphNote,
  rules: Rules,
  named: Named | undefined,
  spans: number,
  signal: AbortSignal,
  collect?: ReadResult[],
): Promise<'excluded' | 'unchecked' | 'fine'> {
  let next: ReadArgs['lines'];
  let version: string | undefined;
  // Held together until it is judged: what is excluded can go over from one span to the next.
  let text = '';
  for (let span = 0; span < spans; span += 1) {
    const { vault, path } = note;
    const read = await api.call(
      'read',
      {
        vault,
        note: path,
        ...(next === undefined ? {} : { lines: next }),
        ...(collect ? { verbosity: 'detailed' as const } : {}),
      },
      { signal },
    );
    signal.throwIfAborted();
    collect?.push(read);
    // Spans of two versions of a note are the text of neither.
    const { checksum } = read.loc as NoteLoc;
    if (version !== undefined && checksum !== version) return 'unchecked';
    version = checksum;
    text += `${read.text}\n`;
    if (excludesText(rules, text)) return 'excluded';
    // The graph leaves out some kinds of links, so a title is looked up here as well.
    const links = named
      ? linksOf(text).map((target) => ({
          target,
          places: [...new Set([bare(target), target])].flatMap(
            (name) => named.get(noteKey(note.vault, name)) ?? [],
          ),
        }))
      : [];
    const isOut = ({ path, title }: Place) =>
      excludesPath(rules, path) || excludesText(rules, title);
    if (links.some(({ target, places }) => excludesTarget(rules, target) || places.some(isOut)))
      return 'excluded';
    if (read.cut) return 'unchecked';
    // Where a link leads that names nothing in the lists, nobody can tell.
    if (!read.truncated) return links.every((l) => l.places.length > 0) ? 'fine' : 'unchecked';
    if (!read.next) return 'unchecked';
    next = read.next;
  }
  return 'unchecked';
}
