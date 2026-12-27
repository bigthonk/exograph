import type { LinksResult, NoteLoc } from '../api/generated';

// A note-level citation has no target line id, so asking links for just the
// corrected line would miss it (eval/impact).
export const DEPTH = 3;
export const LIMIT = 50;
export const MAX_PAGES = 4;

const CHECKSUM_RE = /^sha256:[0-9a-f]{64}$/;
const LINE_ID_RE = /^[0-9a-f]{12}$/;

/** Matches the contract's SHA-256 note checksum format (`sha256:` + 64 lowercase hex digits). */
export function isValidRevision(value: unknown): value is string {
  return typeof value === 'string' && CHECKSUM_RE.test(value);
}

/** Matches the contract's 12-hex observation line id (`^[0-9a-f]{12}$`). */
export function isValidLineId(value: unknown): value is string {
  return typeof value === 'string' && LINE_ID_RE.test(value);
}

/** Matches the contract's 1-based inclusive `[first, last]` line span. */
export function isValidLineSpan(value: unknown): value is [number, number] {
  return (
    Array.isArray(value) &&
    value.length === 2 &&
    typeof value[0] === 'number' &&
    typeof value[1] === 'number' &&
    Number.isSafeInteger(value[0]) &&
    Number.isSafeInteger(value[1]) &&
    value[0] >= 1 &&
    value[1] >= value[0]
  );
}

/** Rejects non-strings, empty strings and control-character note paths. */
export function isValidNotePath(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0 && !/[\r\n\0]/.test(value);
}

export function nextCursor(pages: LinksResult[]) {
  const last = pages.at(-1);
  if (!last?.more || !last.cursor || pages.length >= MAX_PAGES) return;
  if (!pages.slice(0, -1).some((page) => page.cursor === last.cursor)) return last.cursor;
}

interface Step {
  from: NoteLoc;
  relation: string;
}

export interface Dependent {
  key: string;
  revision: string;
  text: string | undefined;
  path: Step[];
}

function sameNote(a: NoteLoc, b: NoteLoc) {
  return a.note === b.note && a.checksum === b.checksum;
}

function isObject(value: unknown): boolean {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

export function dependents(source: NoteLoc, corrected: string, pages: LinksResult[]) {
  const rows: Dependent[] = [];
  const edges: (Step & { to: NoteLoc; text: string | undefined })[] = [];
  // Only the last cursor is outstanding. A cut or missing edge on any page
  // remains a gap, even after reaching the end of the listing.
  let incomplete = pages.at(-1)?.more ?? true;
  const revisions = new Map([[source.note, source.checksum]]);
  for (const answer of pages) {
    if (!Array.isArray(answer.edges)) {
      incomplete = true;
      continue;
    }
    if (answer.cut || typeof answer.more !== 'boolean' || answer.edges.length > LIMIT)
      incomplete = true;
    for (const edge of answer.edges.slice(0, LIMIT)) {
      if (!isObject(edge) || typeof edge.kind !== 'string') {
        incomplete = true;
        continue;
      }
      const { kind, from, to, name, depth, cut, text } = edge;
      if (kind !== 'relation') continue;
      if (
        cut ||
        !isObject(from) ||
        !isObject(to) ||
        from.cut ||
        to.cut ||
        !('note' in from) ||
        !('note' in to) ||
        !isValidNotePath(from.note) ||
        !isValidNotePath(to.note) ||
        !isValidRevision(from.checksum) ||
        typeof to.checksum !== 'string' ||
        !to.checksum ||
        (from.line_id !== undefined && !isValidLineId(from.line_id)) ||
        (to.line_id !== undefined && !isValidLineId(to.line_id)) ||
        (from.lines !== undefined && !isValidLineSpan(from.lines)) ||
        (to.lines !== undefined && !isValidLineSpan(to.lines)) ||
        from.vault !== source.vault ||
        to.vault !== source.vault ||
        typeof name !== 'string' ||
        !name ||
        (text !== undefined && typeof text !== 'string') ||
        !Number.isSafeInteger(depth) ||
        depth < 1 ||
        depth > DEPTH
      ) {
        incomplete = true;
        continue;
      }
      // Never stitch paths or keep earlier rows across a change of revision.
      for (const loc of [from, to]) {
        if (revisions.has(loc.note) && revisions.get(loc.note) !== loc.checksum)
          return { rows: [], incomplete: true, changed: true };
        revisions.set(loc.note, loc.checksum);
      }
      if (!isValidRevision(to.checksum)) {
        incomplete = true;
        continue;
      }
      edges.push({ from, to, relation: name, text });
    }
  }
  // A missing intermediate breaks the path. A pointer to a different
  // line of a visible note is simply unrelated.
  if (
    edges.some(({ to }) => to.note !== source.note && !edges.some(({ from }) => sameNote(to, from)))
  )
    incomplete = true;

  // links expands whole notes. Two pointers in the same note can arrive at
  // the same server depth even when one points to the other. Walk all pages
  // breadth first by line, preferring citations among equally short paths.
  edges.sort((a, b) => Number(b.relation === 'src') - Number(a.relation === 'src'));
  const seen = new Set<string>();
  let frontier: { loc: NoteLoc; path: Step[] }[] = [{ loc: source, path: [] }];
  for (let hop = 1; hop <= DEPTH && frontier.length; hop++) {
    const next: typeof frontier = [];
    for (const { from, to, relation, text } of edges) {
      // A replacement pointer records the correction itself.
      if (
        relation === 'supersedes' ||
        (from.note === source.note &&
          (from.line_id === source.line_id || from.line_id === corrected))
      )
        continue;
      const key = JSON.stringify([from.note, from.line_id ?? from.lines]);
      if (seen.has(key)) continue;
      const parent = frontier.find(
        ({ loc }) => sameNote(to, loc) && (!to.line_id || to.line_id === loc.line_id),
      );
      if (!parent) continue;
      seen.add(key);
      if (hop === DEPTH) incomplete = true;
      const path = [{ from, relation }, ...parent.path];
      rows.push({ key, revision: from.checksum, text, path });
      next.push({ loc: from, path });
    }
    frontier = next;
  }
  return { rows, incomplete };
}
