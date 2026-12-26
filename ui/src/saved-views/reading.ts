// What a saved view holds now, line by line, with the caller's access as it is now. It is
// read from the reference itself and not from the view resolveView gives: that one leaves
// out what it cannot find, and here "gone", "closed to you" and "not reached" must stay
// apart. Read-only: `GET /api/graph` lists the notes, `read` gives their lines.

import { ApiError, type ApiClient } from '../api/client';
import type { GraphNote, NoteLoc, ObsLine, ReadArgs, Session } from '../api/generated';
import { asOfDay } from '../atlas/day';
import { topFolder } from '../atlas/model';
import { inTurn } from '../briefing/load';
import {
  currentDay,
  firstReplacementStart,
  hasDrift,
  holdsOn,
  isSuperseded,
  rawLine,
  replacementsOn,
  standing,
  type KnownOfLine,
} from '../provenance';
import { UNAVAILABLE, type Checkpoint, type Marks } from './checkpoint';
import { MAX_PAGES, openReference, type Opened } from './reference';

/** Notes one check reads. A checkpoint needs all of a view's notes to be among them. */
export const MAX_NOTES = 100;
/** Entries a checkpoint holds, which keeps it well inside what a browser stores. */
export const MAX_ENTRIES = 2000;
const MAX_SPANS = 5;
const IN_FLIGHT = 4;

export interface Entry {
  vault: string;
  note: string;
  title: string;
  /** Selectors of the note and the line, as the checkpoint names them. */
  noteKey: string;
  lineKey: string;
  line: ObsLine;
  /** Its text, and when the lines that replace it start. */
  known: KnownOfLine;
  marks: Marks;
  /** Why the view leaves the line out although its note holds it; null for an entry. */
  out: 'date' | 'filters' | null;
}

export interface ListedNote {
  vault: string;
  path: string;
  title: string;
  /** Whether it was read to its end. */
  read: boolean;
}

export interface Reading {
  at: number;
  reader: string;
  asOf: string | null;
  /** The day the lines are judged on: the view's date, else today. */
  day: string;
  /** The view names notes (pins, a selected note) and is about those alone. */
  chosen: boolean;
  /** The view's vaults open to the reader, and whether all of what was looked for there is known. */
  vaults: ReadonlyMap<string, 'whole' | 'partial'>;
  /** The notes looked at, by selector. */
  notes: ReadonlyMap<string, ListedNote>;
  /** Every line of the notes read, those the view leaves out included. */
  entries: Entry[];
  /** Notes the view names that a whole listing does not have. */
  absent: number;
  /** Notes, or of a view that names none its vault, that are not open to the reader. */
  shut: number;
  gaps: {
    /** The list of notes, or of readable vaults, was not read to its end. */
    listing: boolean;
    /** Notes that were not read, or not to their end. */
    notes: number;
    /** More entries than a checkpoint holds. */
    entries: boolean;
    /** The server shortened the list of vaults, so a missing one may be open. */
    reach: boolean;
  };
}

export function isWhole({ gaps }: Reading): boolean {
  return !gaps.listing && gaps.notes === 0 && !gaps.entries && !gaps.reach;
}

/** Reads the view of `fragment`; the notes of `checkpoint` come first when there is a limit. */
export async function readView(
  fragment: string,
  api: ApiClient,
  session: Session,
  checkpointFor: (reader: string) => Checkpoint | null,
  signal: AbortSignal,
): Promise<Reading> {
  const opened = await openReference(fragment, session.mode);
  const { actor, chain } = session.caller;
  const reader = await opened.id('reader', actor, ...chain);
  const known = checkpointFor(reader);
  try {
    return await readOnce(opened, reader, known, api, session, signal);
  } catch (error) {
    // The vault changed between two pages: nothing of the first listing is kept.
    if (!(error instanceof ApiError && error.code === 'cursor_expired')) throw error;
    signal.throwIfAborted();
    return readOnce(opened, reader, known, api, session, signal);
  }
}

async function readOnce(
  { p, id, asOf }: Opened,
  reader: string,
  known: Checkpoint | null,
  api: ApiClient,
  session: Session,
  signal: AbortSignal,
): Promise<Reading> {
  const at = Date.now();
  const reach = session.cut === true || session.vaults.cut === true;
  const readable = new Map<string, string>();
  for (const vault of session.vaults.read) readable.set(await id('vault', vault), vault);

  const chosenKeys = new Set(p.getAll('pin'));
  const home = p.get('vault');
  if (home && p.has('note')) chosenKeys.add(`${home}.${p.get('note') ?? ''}`);
  const chosen = chosenKeys.size > 0;
  const vaultOf = (key: string) => key.split('.')[0] ?? '';
  const hidden = new Set(p.getAll('hide'));
  const wanted = chosen
    ? new Set([...chosenKeys].map(vaultOf))
    : new Set((home ? [home] : [...readable.keys()]).filter((key) => !hidden.has(key)));

  const filters = {
    folder: home ? (p.get('within') ?? p.get('folder')) : null,
    categories: new Set(p.getAll('category')),
    prov: new Set(p.getAll('prov')),
    kinds: new Set(p.getAll('kind')),
    drifted: p.get('drifted') === '1',
    superseded: p.get('superseded') === '1',
  };
  // A category is known here by its selector alone. One that no line has any more still
  // filters, where resolveView would drop it and show everything.
  const selectors = new Map<string, Promise<string>>();
  const selector = (kind: string, ...parts: string[]) => {
    const key = JSON.stringify([kind, ...parts]);
    const made = selectors.get(key) ?? id(kind, ...parts);
    selectors.set(key, made);
    return made;
  };
  const hasCategory = async (category: string) =>
    filters.categories.has(await selector('category', category));

  /** Whether a listed note can hold an entry: its counts are of the day the listing is for. */
  const mayHold = async (note: GraphNote) => {
    if (note.lines === 0 || (asOf !== null && note.valid_lines === 0)) return false;
    if (
      filters.folder &&
      (await selector('folder', note.vault, topFolder(note.path))) !== filters.folder
    )
      return false;
    if (
      filters.prov.size &&
      !Object.entries(note.prov).some(([k, n]) => filters.prov.has(k) && Number(n) > 0)
    )
      return false;
    if (
      filters.kinds.size &&
      !Object.entries(note.kinds).some(([k, n]) => filters.kinds.has(k) && Number(n) > 0)
    )
      return false;
    if (filters.drifted && note.drifted === 0) return false;
    if (filters.superseded && note.superseded === 0) return false;
    if (filters.categories.size === 0 || note.cut) return true;
    return (await Promise.all(note.categories.map(hasCategory))).some(Boolean);
  };

  // ---- which notes ----

  const vaults = new Map<string, 'whole' | 'partial'>();
  const found = new Map<string, GraphNote>();
  const open = [...wanted].filter((key) => readable.has(key));
  let pages = MAX_PAGES;
  for (const [i, key] of open.entries()) {
    const vault = readable.get(key) ?? '';
    const pending = new Set([...chosenKeys].filter((one) => vaultOf(one) === key));
    let cursor: string | undefined;
    let whole = false;
    let cut = false;
    // Every vault still to come keeps a page, so that a large one cannot hide the others.
    while (pages > open.length - 1 - i) {
      signal.throwIfAborted();
      pages -= 1;
      let page;
      try {
        page = await api.get(
          'graph',
          { vault, ...(asOf ? { as_of: asOf } : {}), ...(cursor ? { cursor } : {}) },
          { signal },
        );
      } catch (error) {
        // Refused though the session names it: that is no list to conclude anything from.
        if (error instanceof ApiError && error.status === 404) break;
        throw error;
      }
      const listing = page.vaults.find((one) => one.id === vault);
      if (!listing) break;
      cut ||= !!page.cut || !!listing.cut || !!listing.folders?.some((folder) => folder.cut);
      await Promise.all(
        (listing.folders ?? [])
          .flatMap((folder) => folder.notes)
          .map(async (note) => {
            if (note.vault !== vault) return;
            const noteKey = `${key}.${await id('note', vault, note.path)}`;
            if (
              chosen ? pending.delete(noteKey) : known?.notes.has(noteKey) || (await mayHold(note))
            )
              found.set(noteKey, note);
          }),
      );
      if (chosen && pending.size === 0) {
        whole = true;
        break;
      }
      if (!page.more) {
        whole = !cut;
        break;
      }
      if (!page.cursor || page.cursor === cursor) break;
      cursor = page.cursor;
    }
    vaults.set(key, whole ? 'whole' : 'partial');
  }

  // ---- their lines ----

  const byPath = (a: GraphNote, b: GraphNote) =>
    a.vault === b.vault ? (a.path < b.path ? -1 : 1) : a.vault < b.vault ? -1 : 1;
  const order = [...found].sort(([a, x], [b, y]) => {
    const first = Number(known?.notes.has(b) ?? false) - Number(known?.notes.has(a) ?? false);
    return first || byPath(x, y);
  });
  const notes = new Map<string, ListedNote>();
  const read = await inTurn(
    order.map(([noteKey, note], i) => async () => {
      const lines = i < MAX_NOTES ? await readLines(api, note, signal) : null;
      notes.set(noteKey, {
        vault: note.vault,
        path: note.path,
        title: note.title,
        read: lines !== null,
      });
      return { noteKey, note, lines: lines ?? [] };
    }),
    IN_FLIGHT,
  );
  const starts = await replacementStarts(read, api, signal);
  const now = asOf === null ? null : asOfDay(asOf);
  const day = now ?? currentDay(read.flatMap(({ lines }) => lines.map(({ line }) => line.written)));

  const outside = async (line: ObsLine): Promise<Entry['out']> => {
    if (now !== null && !holdsOn(line, now)) return 'date';
    const kind = line.author.kind === 'mixed' ? 'ai' : line.author.kind;
    const passes =
      (!filters.prov.size || filters.prov.has(line.provenance ?? 'none')) &&
      (!filters.kinds.size || filters.kinds.has(kind)) &&
      (!filters.drifted || hasDrift(line.anchors)) &&
      (!filters.superseded || isSuperseded(line)) &&
      (!filters.categories.size || (await hasCategory(line.category)));
    return passes ? null : 'filters';
  };
  const mark = async (...parts: string[]) => (await id(...parts)).slice(0, 16);
  const entries = await Promise.all(
    read
      .sort((a, b) => byPath(a.note, b.note))
      .flatMap(({ noteKey, note, lines }) =>
        lines.map(async ({ lineId, line, raw }): Promise<Entry> => {
          const lineKey = await id('line', note.vault, note.path, lineId);
          // Its own record names the first start, unless it has an end of its own. So two
          // readings of a line agree whatever else each of them read.
          const known: KnownOfLine = needsStart({ line, raw })
            ? { raw, startOf: (loc) => starts.of.get(placeOf(loc)) }
            : { raw };
          const by = replacementsOn(line, day, known)
            .map(({ loc, started }) => JSON.stringify([loc.vault, loc.note, loc.line_id, started]))
            .sort();
          const code = line.anchors.map(async ({ drift }, i) =>
            drift === 'unresolved'
              ? UNAVAILABLE
              : (await id('code', lineKey, String(i), drift)).slice(0, 8),
          );
          return {
            vault: note.vault,
            note: note.path,
            title: note.title,
            noteKey,
            lineKey,
            line,
            known,
            marks: [
              await mark('standing', lineKey, standing(line, day, known).state, ...by),
              (await Promise.all(code)).join('.'),
              line.write_id ? await mark('write', line.write_id) : '',
            ],
            out: await outside(line),
          };
        }),
      ),
  );

  const missing = [...chosenKeys].filter((key) => !found.has(key));
  return {
    at,
    reader,
    asOf,
    day,
    chosen,
    vaults,
    notes,
    entries,
    absent: missing.filter((key) => vaults.get(vaultOf(key)) === 'whole').length,
    // A vault that a shortened list does not name may be open.
    shut: reach
      ? 0
      : chosen
        ? missing.filter((key) => !vaults.has(vaultOf(key))).length
        : [...wanted].filter((key) => !vaults.has(key)).length,
    gaps: {
      listing: [...vaults.values()].includes('partial'),
      notes: [...notes.values()].filter((note) => !note.read).length + starts.unread,
      entries: entries.filter((entry) => !entry.out).length > MAX_ENTRIES,
      reach,
    },
  };
}

interface Line {
  lineId: string;
  line: ObsLine;
  raw: string | undefined;
}

const placeOf = ({ vault, note, line_id }: NoteLoc) => JSON.stringify([vault, note, line_id]);

/** Whether only its replacements can tell when `line` was replaced (contract 4.2). */
const needsStart = ({ line, raw }: Pick<Line, 'line' | 'raw'>) =>
  (line.superseded_by?.length ?? 0) > 0 && firstReplacementStart(line, raw) === undefined;

/** When the lines that replace those read start, also of notes outside the view. */
async function replacementStarts(
  read: ReadonlyArray<{ note: Pick<GraphNote, 'vault' | 'path'>; lines: Line[] }>,
  api: ApiClient,
  signal: AbortSignal,
) {
  const of = new Map<string, string | undefined>();
  const add = (lines: Line[]) => {
    for (const { line } of lines) of.set(placeOf(line.loc), line.valid?.from);
  };
  const seen = new Set<string>();
  for (const { note, lines } of read) {
    seen.add(JSON.stringify([note.vault, note.path]));
    add(lines);
  }
  const others = new Map<string, { vault: string; path: string }>();
  for (const line of read.flatMap(({ lines }) => lines).filter(needsStart))
    for (const { vault, note } of line.line.superseded_by ?? []) {
      const key = JSON.stringify([vault, note]);
      if (!seen.has(key)) others.set(key, { vault, path: note });
    }
  let unread = Math.max(0, others.size - MAX_NOTES);
  await inTurn(
    [...others.values()].slice(0, MAX_NOTES).map((note) => async () => {
      const lines = await readLines(api, note, signal);
      if (lines) add(lines);
      else unread += 1;
    }),
    IN_FLIGHT,
  );
  return { of, unread };
}

/** The observation lines of a note, or null when not all of them could be read. */
async function readLines(
  api: ApiClient,
  { vault, path }: Pick<GraphNote, 'vault' | 'path'>,
  signal: AbortSignal,
): Promise<Line[] | null> {
  const lines = new Map<string, Line>();
  let span: [number, number] | undefined;
  let checksum: string | undefined;
  for (let i = 0; i < MAX_SPANS; i += 1) {
    signal.throwIfAborted();
    const args: ReadArgs = { vault, note: path, verbosity: 'detailed', max_lines: 2000 };
    let read;
    try {
      read = await api.call('read', span ? { ...args, lines: span } : args, { signal });
    } catch (error) {
      // One note that cannot be read is a gap. A server that cannot answer is an error.
      if (error instanceof ApiError && ![0, 401, 409, 429, 503].includes(error.status)) return null;
      throw error;
    }
    if (read.cut || !('note' in read.loc)) return null;
    // Two versions of a note make no reading of either.
    if (checksum !== undefined && read.loc.checksum !== checksum) return null;
    checksum = read.loc.checksum;
    for (const line of read.lines ?? []) {
      const lineId = line.loc.line_id;
      if (line.cut || line.loc.cut || !lineId) return null;
      // Identical lines of one note share an id (contract 4.4): the first stands for them.
      if (!lines.has(lineId)) lines.set(lineId, { lineId, line, raw: rawLine(read, line) });
    }
    if (!read.truncated) return [...lines.values()];
    if (!read.next || (span && read.next[0] <= span[0])) return null;
    span = read.next;
  }
  return null;
}
