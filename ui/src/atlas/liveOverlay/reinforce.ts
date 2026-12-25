// Whether a new line reinforces a claim, from what the server says of both: `links` for the
// lines that endorse it, then `read` and `links` for what stands behind it, as
// ../resonance/README.md asks, called as the viewer. Nothing here is kept or shown.

import type { ApiClient } from '../../api/client';
import type { Link, LinkEnd, LinksArgs, NoteLoc, ReadResult } from '../../api/generated';
import { classify, lineKey, type Classified, type LineId } from '../resonance';

type Caller = Pick<ApiClient, 'call'>;

/** At most this many calls for one claim. A claim that needs more is not judged. */
export const MAX_CALLS = 24;
/** As many lines as one `read` gives, and edges as one `links` does. */
const MAX_LINES = 2000;
const MAX_EDGES = 200;

export interface Weighed {
  resonance: Classified;
  /** The same answers without the new lines: what was known before them. */
  before: Classified;
  /** Every vault something of it is in: when one can no longer be read, it is not shown. */
  vaults: ReadonlySet<string>;
  /** Every note whose change could change it, as `vault\0note`. */
  notes: ReadonlySet<string>;
}

export function noteId({ vault, note }: Pick<NoteLoc, 'vault' | 'note'>): string {
  return `${vault}\u0000${note}`;
}

export function lineOf(end: LinkEnd): LineId | null {
  return 'note' in end && end.line_id !== undefined
    ? { vault: end.vault, note: end.note, line_id: end.line_id }
    : null;
}

/** What the records say of a claim, or of a line behind it. */
const KINDS: NonNullable<LinksArgs['kind']> = ['relation', 'anchor', 'evidence'];

/** The links of a new line, once it is indexed, or null when the answer is not whole. */
export async function linksOf(api: Caller, at: LineId, signal: AbortSignal) {
  const answer = await api.call(
    'links',
    { ...at, kind: KINDS, direction: 'out', depth: 1, limit: MAX_EDGES },
    { signal },
  );
  return answer.cut || answer.more ? null : (answer.edges ?? []);
}

/**
 * The claim with what backs it, or null when its records could not all be read: a claim is
 * not called reinforced on a part of them. `asks` hears of each note before it is read.
 */
export async function weigh(
  api: Caller,
  claim: LineId,
  fresh: { lines: readonly LineId[]; links: readonly Link[] },
  signal: AbortSignal,
  asks: (note: Pick<NoteLoc, 'vault' | 'note'>) => void = () => undefined,
): Promise<Weighed | null> {
  const links: Link[] = [...fresh.links];
  const reads = new Map<string, ReadResult>();
  const vaults = new Set([claim.vault]);
  const asked = new Set(fresh.lines.map(lineKey));
  let calls = 0;
  const spend = () => {
    calls += 1;
    return calls <= MAX_CALLS;
  };
  const follow = async (at: LineId, direction: 'out' | 'both') => {
    asked.add(lineKey(at));
    let cursor: string | undefined;
    do {
      if (!spend()) return false;
      const page = await api.call(
        'links',
        {
          ...at,
          kind: KINDS,
          direction,
          depth: 1,
          limit: MAX_EDGES,
          ...(cursor === undefined ? {} : { cursor }),
        },
        { signal },
      );
      links.push(...(page.edges ?? []));
      if (page.cut || (page.more && page.cursor === undefined)) return false;
      cursor = page.more ? page.cursor : undefined;
    } while (cursor !== undefined);
    return true;
  };
  const open = async ({ vault, note }: Pick<NoteLoc, 'vault' | 'note'>) => {
    if (!spend()) return false;
    asks({ vault, note });
    vaults.add(vault);
    const args = { vault, note, verbosity: 'detailed', max_lines: MAX_LINES } as const;
    reads.set(noteId({ vault, note }), await api.call('read', args, { signal }));
    return true;
  };

  if (!(await follow(claim, 'both')) || !(await open(claim))) return null;
  for (;;) {
    const found = classify({ claim, reads: [...reads.values()], links });
    const gaps = [...found.gaps, ...found.reactions.flatMap((reaction) => reaction.gaps)];
    let more = false;
    for (const { reason, at, to } of gaps) {
      if (reason === 'unread' && to && !reads.has(noteId(to))) {
        if (!(await open(to))) return null;
        more = true;
      } else if (reason === 'unlinked' && !asked.has(lineKey(at))) {
        if (!(await follow(at, 'out'))) return null;
        more = true;
      }
    }
    if (more) continue;
    if (!found.loaded) return null;
    const lines = new Set(fresh.lines.map(lineKey));
    const isFresh = (link: Link) => {
      const from = lineOf(link.from);
      return from !== null && lines.has(lineKey(from));
    };
    const before = classify({
      claim,
      reads: [...reads.values()],
      links: links.filter((link) => !isFresh(link)),
    });
    const ends = links.flatMap(({ from, to }) => [from, to]).filter((end) => 'note' in end);
    return {
      resonance: found,
      before,
      vaults: new Set([...vaults, ...ends.map(({ vault }) => vault)]),
      notes: new Set([noteId(claim), ...reads.keys(), ...ends.map(noteId)]),
    };
  }
}
