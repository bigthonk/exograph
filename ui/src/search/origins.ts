// Which hits of a search share a recorded origin (README.md, design spec 8.2). An origin is
// where the citations of a line end: a source, a code file or a commit, by the rules of
// ../atlas/resonance (#653). Hits are never put together by what they say.

import { ApiError, type ApiClient } from '../api/client';
import type { Hit, Link, LinkEnd, LinksArgs, NoteLoc, ReadResult } from '../api/generated';
import {
  classify,
  lineKey,
  type GapReason,
  type LineId,
  type OriginPlace,
} from '../atlas/resonance/classify';
import { isSource } from '../provenance';
import { isNoteLoc, noteKey } from './loc';

/** At most this many calls for one hit. One that needs more is left on its own. */
export const MAX_CALLS = 12;
/** Hits looked up at a time: the browser has six connections for all tabs of the page. */
const AT_ONCE = 3;
/** As many edges as one `links` gives, and lines as one `read` does. */
const MAX_EDGES = 200;
const MAX_LINES = 2000;
const KINDS: NonNullable<LinksArgs['kind']> = ['relation', 'anchor'];

export type TieKind = 'contradicts' | 'supersedes';

/** A recorded disagreement or correction between a hit's line and another line. */
export interface Tie {
  kind: TieKind;
  /** Whether the hit says it of the other line, or that line of the hit. */
  by: 'hit' | 'other';
  other: LineId;
  /** The other line as written, when the answer had it. */
  text?: string;
}

/**
 * - `traced`: every citation led to an origin.
 * - `none`: the line cites nothing. That is what the record says, not a gap in it.
 * - `gap`: a citation could not be followed to its end (`gaps` says why).
 * - `failed`: the records could not be asked for.
 * - `apart`: code, history or a whole note, which has no line to trace.
 * - `held`: it is being looked up again (`held`).
 */
export type OriginState = 'traced' | 'none' | 'gap' | 'failed' | 'apart' | 'held';

export interface HitOrigin {
  state: OriginState;
  /** The origins found; all of them only when `traced`. */
  places: readonly OriginPlace[];
  /** `limit`: it takes more calls than one hit is given, or an answer was shortened. */
  gaps: ReadonlyArray<GapReason | 'limit'>;
  ties: readonly Tie[];
  /** It is written down as one of these, of a line that cannot be opened here or is not named. */
  loose: readonly TieKind[];
  /** `ties` and `loose` may lack some: that none is given does not say that none is recorded. */
  untold: boolean;
  /** For `held`: the key of the group it was in. */
  key?: string;
}

const APART: HitOrigin = {
  state: 'apart',
  places: [],
  gaps: [],
  ties: [],
  loose: [],
  untold: false,
};

type Caller = Pick<ApiClient, 'call'>;

function lineOf(end: LinkEnd): LineId | null {
  return 'note' in end && end.line_id !== undefined
    ? { vault: end.vault, note: end.note, line_id: end.line_id }
    : null;
}

/** The line a hit is, if it is one of a note that cites. */
export function hitLine(hit: Hit): LineId | null {
  return hit.scope === 'notes' && isNoteLoc(hit.loc) && !isSource(hit.loc.note)
    ? lineOf(hit.loc)
    : null;
}

/** The origin of a hit that needs no call: a line of a source, or none to trace. */
export function knownOrigin(hit: Hit): HitOrigin | null {
  if (hit.scope !== 'notes' || !isNoteLoc(hit.loc)) return APART;
  if (isSource(hit.loc.note)) return { ...APART, state: 'traced', places: [hit.loc] };
  return hitLine(hit) ? null : APART;
}

/**
 * Asks each question of one round once, whichever hits ask it. After a failure that the next
 * question would meet as well, none is asked: a line or note that is gone is its own trouble,
 * anything else is the server's.
 */
class Records {
  private readonly asked = new Map<string, Promise<unknown>>();
  private refusal: ApiError | undefined;
  private readonly api: Caller;
  private readonly signal: AbortSignal;

  constructor(api: Caller, signal: AbortSignal) {
    this.api = api;
    this.signal = signal;
  }

  private once<T>(key: string, ask: () => Promise<T>): Promise<T> {
    const known = this.asked.get(key) as Promise<T> | undefined;
    if (known) return known;
    if (this.refusal) return Promise.reject(this.refusal);
    const asked = ask().catch((cause: unknown) => {
      const failure = cause instanceof ApiError ? cause : new ApiError(0, 'network', String(cause));
      if (failure.code !== 'not_found') this.refusal ??= failure;
      throw failure;
    });
    this.asked.set(key, asked);
    return asked;
  }

  links(at: LineId, direction: 'out' | 'both', cursor: string | undefined) {
    return this.once(JSON.stringify(['links', lineKey(at), direction, cursor]), () =>
      this.api.call(
        'links',
        {
          vault: at.vault,
          note: at.note,
          line_id: at.line_id,
          kind: KINDS,
          direction,
          depth: 1,
          limit: MAX_EDGES,
          ...(cursor === undefined ? {} : { cursor }),
        },
        { signal: this.signal },
      ),
    );
  }

  read({ vault, note }: Pick<NoteLoc, 'vault' | 'note'>) {
    return this.once(JSON.stringify(['read', vault, note]), () =>
      this.api.call(
        'read',
        { vault, note, verbosity: 'detailed', max_lines: MAX_LINES },
        { signal: this.signal },
      ),
    );
  }
}

/** What a hit's line contradicts or replaces, and what does so to it. */
function tiesOf(claim: LineId, links: readonly Link[]): Tie[] {
  const ties = new Map<string, Tie>();
  const own = lineKey(claim);
  for (const { kind, name, from, to, text } of links) {
    if (kind !== 'relation' || (name !== 'contradicts' && name !== 'supersedes')) continue;
    const [source, target] = [lineOf(from), lineOf(to)];
    if (!source || !target) continue;
    const by = lineKey(source) === own ? 'hit' : 'other';
    const other = by === 'hit' ? target : source;
    ties.set(JSON.stringify([name, by, lineKey(other)]), {
      kind: name,
      by,
      other,
      ...(by === 'other' && text !== undefined ? { text } : {}),
    });
  }
  return [...ties.values()];
}

/** The kinds of tie a line declares for which no other line was found. */
function looseTies(hit: Hit, ties: readonly Tie[]): TieKind[] {
  const { line } = hit;
  if (!line) return [];
  const declared: Record<TieKind, boolean> = {
    contradicts: line.category === 'contradiction',
    supersedes: line.category === 'supersedes' || line.category === 'superseded',
  };
  return (['contradicts', 'supersedes'] as const).filter((kind) => {
    const pointers = line.pointers.filter(({ type }) => type === kind);
    const named = new Set(pointers.map((p) => `${p.target}\n${p.line_id}`));
    const found = ties.filter((tie) => tie.by === 'hit' && tie.kind === kind).length;
    return (declared[kind] && pointers.length === 0) || named.size > found;
  });
}

async function traceHit(
  records: Records,
  hit: Hit,
  claim: LineId,
): Promise<{ origin: HitOrigin; error?: ApiError }> {
  const loc = hit.loc as NoteLoc;
  const about: Link[] = [];
  const links: Link[] = [];
  // The search answered with the line itself: its note is read only if a citation needs it.
  const reads = new Map<string, ReadResult>();
  const own: ReadResult = {
    loc: { ...loc, lines: loc.lines ?? [1, 1] },
    text: (hit.text ?? []).join('\n'),
    truncated: true,
    lines: hit.line ? [hit.line] : [],
  };
  const asked = new Set<string>();
  const spent = { calls: 0, short: false };
  const spend = () => {
    spent.calls += 1;
    if (spent.calls > MAX_CALLS) spent.short = true;
    return !spent.short;
  };
  const follow = async (at: LineId, direction: 'out' | 'both', into: Link[]) => {
    asked.add(lineKey(at));
    let cursor: string | undefined;
    do {
      if (!spend()) return;
      const page = await records.links(at, direction, cursor);
      into.push(...(page.edges ?? []));
      if (page.cut || (page.more && page.cursor === undefined)) spent.short = true;
      cursor = page.more ? page.cursor : undefined;
    } while (cursor !== undefined);
  };

  // What contradicts or corrects the line is told also when its citations cannot be followed.
  const told = (whole: boolean) => {
    const ties = tiesOf(claim, about);
    return { ties, loose: whole ? looseTies(hit, ties) : [], untold: !whole };
  };
  const failed = (error: unknown, whole: boolean) => {
    if (!(error instanceof ApiError)) throw error;
    return { origin: { ...APART, state: 'failed' as const, ...told(whole) }, error };
  };

  try {
    await follow(claim, 'both', about);
  } catch (error) {
    return failed(error, false);
  }
  // A line that was shortened may cite and say more than is here.
  const cut = !hit.line || hit.cut === true || hit.line.cut === true;
  const whole = !spent.short && !cut;
  if (cut) spent.short = true;
  // Who agrees with the line, or cites it, is no origin of it: only what it points at counts.
  const mine = lineKey(claim);
  links.push(
    ...about.filter(({ from }) => {
      const at = lineOf(from);
      return at !== null && lineKey(at) === mine;
    }),
  );
  let found = classify({ claim, reads: [own], links });
  try {
    while (!spent.short) {
      let more = false;
      for (const { reason, at, to } of [
        ...found.gaps,
        ...found.reactions.flatMap((reaction) => reaction.gaps),
      ]) {
        if (reason === 'unread' && to && !reads.has(noteKey(to.vault, to.note))) {
          if (!spend()) break;
          reads.set(noteKey(to.vault, to.note), await records.read(to));
          more = true;
        } else if (reason === 'unlinked' && !asked.has(lineKey(at))) {
          await follow(at, 'out', links);
          more = true;
        }
      }
      if (!more) break;
      found = classify({ claim, reads: [own, ...reads.values()], links });
    }
  } catch (error) {
    return failed(error, whole);
  }

  const gaps = new Set<GapReason | 'limit'>(
    [...found.gaps, ...found.reactions.flatMap((reaction) => reaction.gaps)].map(
      ({ reason }) => reason,
    ),
  );
  if (spent.short) {
    // What was not asked for is no trouble of the records.
    gaps.delete('unread');
    gaps.delete('unlinked');
    gaps.add('limit');
  }
  const places = found.origins.flatMap((origin) => origin.places);
  return {
    origin: {
      state: gaps.size > 0 || !found.complete ? 'gap' : places.length > 0 ? 'traced' : 'none',
      places,
      gaps: [...gaps],
      ...told(whole),
    },
  };
}

export interface Traced {
  origins: Map<Hit, HitOrigin>;
  /** Why some hits are `failed`: the first failure. */
  error: ApiError | undefined;
}

/**
 * Follows what each hit cites, as the viewer. Rejects only when `signal` ended it.
 */
export async function traceHits(
  api: Caller,
  hits: readonly Hit[],
  signal: AbortSignal,
): Promise<Traced> {
  const records = new Records(api, signal);
  const origins = new Map<Hit, HitOrigin>();
  const waiting: Array<{ hit: Hit; claim: LineId }> = [];
  for (const hit of hits) {
    const claim = hitLine(hit);
    if (claim) waiting.push({ hit, claim });
    else origins.set(hit, knownOrigin(hit) ?? APART);
  }
  let error: ApiError | undefined;
  const work = async () => {
    for (let next = waiting.shift(); next; next = waiting.shift()) {
      const traced = await traceHit(records, next.hit, next.claim);
      signal.throwIfAborted();
      origins.set(next.hit, traced.origin);
      error ??= traced.error;
    }
  };
  await Promise.all(Array.from({ length: AT_ONCE }, work));
  return { origins, error };
}

// ---- the groups ----

/** A disagreement or correction of a group, with how many of its hits it touches. */
export interface GroupTie extends Tie {
  /** The indexes of the group's hits it is recorded for. */
  of: readonly number[];
  /** The other line, when it is among the hits. */
  hit: number | null;
}

export interface HitGroup {
  key: string;
  /** Indexes among all hits, best ranked first: the first stands for the group. */
  hits: readonly number[];
  /** Null while its origin has not been looked up. */
  origin: HitOrigin | null;
  ties: readonly GroupTie[];
}

/** One string for an origin, whatever version or lines of it were cited. */
export function placeKey(place: OriginPlace): string {
  if ('note' in place) return JSON.stringify(['note', place.vault, place.note]);
  return 'path' in place
    ? JSON.stringify(['code', place.repo, place.path])
    : JSON.stringify(['commit', place.repo, place.commit]);
}

/**
 * The key that hits of one group share: the same origins, all of them known, and the same
 * recorded contradictions and corrections. So a line that disagrees or corrects is never
 * folded under what it speaks against, also when both cite one source. Null for a hit that
 * stands alone.
 */
function groupKey(origin: HitOrigin | null): string | null {
  if (origin?.state === 'held') return origin.key ?? null;
  if (origin?.state !== 'traced' || origin.loose.length > 0) return null;
  const said = origin.ties
    .filter(({ by }) => by === 'hit')
    .map(({ kind, other }) => JSON.stringify([kind, lineKey(other)]));
  return JSON.stringify([[...new Set(origin.places.map(placeKey))].sort(), said.sort()]);
}

/**
 * What stays of an origin while its hit is looked up again: the group it was in, so that no
 * row moves twice. Nothing that names or quotes a record, which may be closed to the viewer
 * since. Null for a hit that stood alone.
 */
export function held(origin: HitOrigin): HitOrigin | null {
  const key = groupKey(origin);
  return key === null ? null : { ...APART, state: 'held', key };
}

/** The hits by recorded origin, each group where its best-ranked hit was. */
export function groupHits(
  hits: readonly Hit[],
  originOf: (hit: Hit) => HitOrigin | null,
): HitGroup[] {
  const groups = new Map<string, { hits: number[]; origins: HitOrigin[] }>();
  const at = new Map<string, number>();
  hits.forEach((hit, index) => {
    const line = hitLine(hit);
    if (line && !at.has(lineKey(line))) at.set(lineKey(line), index);
    const origin = originOf(hit);
    const key = groupKey(origin) ?? `hit ${String(index)}`;
    const group = groups.get(key) ?? { hits: [], origins: [] };
    groups.set(key, group);
    group.hits.push(index);
    if (origin) group.origins.push(origin);
  });
  return [...groups].map(([key, { hits: members, origins }]) => {
    const ties = new Map<string, GroupTie & { of: number[] }>();
    origins.forEach((origin, n) => {
      const index = members[n];
      if (index === undefined) return;
      for (const tie of origin.ties) {
        const same = JSON.stringify([tie.kind, tie.by, lineKey(tie.other)]);
        const known = ties.get(same);
        if (known) known.of.push(index);
        else ties.set(same, { ...tie, of: [index], hit: at.get(lineKey(tie.other)) ?? null });
      }
    });
    const origin = origins.find(({ state }) => state === 'held') ?? origins[0] ?? null;
    return { key, hits: members, origin, ties: [...ties.values()] };
  });
}

/** How many origins the groups are known to have between them. */
export function countOrigins(groups: readonly HitGroup[]): number {
  return new Set(
    groups.flatMap(({ origin }) => (origin?.state === 'traced' ? origin.places.map(placeKey) : [])),
  ).size;
}

// ---- the address ----

/** Whether an address asks for the grouped view: `group=origin`. */
export function readGrouped(params: URLSearchParams): boolean {
  return params.get('group') === 'origin';
}

export function withGrouped(search: string, grouped: boolean): string {
  if (!grouped) return search;
  const params = new URLSearchParams(search);
  params.set('group', 'origin');
  return params.toString();
}
