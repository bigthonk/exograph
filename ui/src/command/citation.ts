import { ApiError, type ApiClient } from '../api/client';
import type { NoteLoc, ObsLine, ReadArgs, Session } from '../api/generated';
import { parseFrontmatter } from '../provenance/frontmatter';
import { pointerText } from '../provenance/model';
import { isSource, noteTitle, textByLine } from '../provenance/note';
import { parseTypedQuery } from '../search/grammar';
import { isNoteLoc } from '../search/loc';

export type Citation = {
  vault: string | undefined;
  note: string;
  line: string | undefined;
  choice?: Target;
};

type Target = Pick<NoteLoc, 'vault' | 'note'>;
type Occurrence = {
  number: number;
  writeId: string | undefined;
  provenance: string;
  preview: string;
};
type Repeated = {
  scope: Target;
  checksum: string;
  pointer: string;
  occurrences: Occurrence[];
  incomplete: boolean;
};
export type Resolution =
  | { found: Target; checksum: string; preview: string | undefined }
  | Repeated
  | { choices: Target[] }
  | { message: string };

export const unavailable = 'Could not verify this citation. Check access or try again later.';
const missing = 'No exact match in this note. Check the title and line ID.';
const maxReads = 25;

// Keep the wiki syntax unchanged. Never copy preview text or let a field
// introduce a second label on a new line.
export function occurrenceText(result: Repeated, occurrence: Occurrence): string | undefined {
  const fields = [
    result.pointer,
    'Vault: ' + result.scope.vault,
    'Note: ' + result.scope.note,
    'Revision: ' + result.checksum,
    'Line in this revision: ' + String(occurrence.number),
    'Write ID: ' + (occurrence.writeId || 'unavailable'),
    'The pointer alone matches multiple occurrences.',
  ];
  if (fields.some((field) => /[\p{Cc}\p{Zl}\p{Zp}]/u.test(field))) return undefined;
  return fields.join('\n');
}

// Reserve the contract's vault prefixes even when the session cannot read them.
// Otherwise team/other/a.md could silently become a path in a different vault.
const prefix = /^(org|(?:team|person|agent)\/[^/:]+)[/:]/;

export function parseCitation(query: string, session: Session): Citation | string | null {
  const text = query.trim();
  const wiki = text.startsWith('[[');
  const malformed = 'Use a note path or [[Title]]. A line ID needs #^ and 12 hex digits.';
  const inner = wiki ? text.slice(2, -2) : text;
  const plain = !wiki && !text.includes('#^');
  if (plain && !/\.md(?:#|$)/.test(text)) return null;
  let vault = prefix.exec(inner)?.[1];
  if (!vault) {
    for (const id of session.vaults.read) {
      if (
        id.length > (vault?.length ?? 0) &&
        (inner.startsWith(id + '/') || inner.startsWith(id + ':'))
      )
        vault = id;
    }
  }
  if (plain) {
    // Keep "who wrote README.md" as search. Brackets make a spaced path explicit.
    if (!vault && /\s/.test(text)) return null;
    // In particular, path:foo.md and vault:org foo.md are ordinary search facets.
    if (parseTypedQuery(text).q !== text.split(/\s+/).join(' ')) return null;
  }
  if (wiki && !text.endsWith(']]')) return malformed;
  const [name, anchor, extra] = inner.split('#');
  if (!name || extra !== undefined || (anchor !== undefined && !/^\^[a-fA-F0-9]{12}$/.test(anchor)))
    return malformed;
  const note = vault ? name.slice(vault.length + 1) : name;
  if (
    /[\\#[\]|\p{Cc}]/u.test(note) ||
    (wiki ? /^[a-z][a-z0-9+.-]*:(?!\s)/i.test(note) : /[:?]/.test(note)) ||
    (vault && vault.split('/').some((part) => part === '.' || part === '..')) ||
    note.trim() !== note ||
    note.split('/').some((part) => !part || part === '.' || part === '..')
  )
    return malformed;
  if (session.cut || session.vaults.cut || (vault && !session.vaults.read.includes(vault)))
    return unavailable;
  return { vault, note, line: anchor?.slice(1).toLowerCase() };
}

function inScope(loc: NoteLoc, citation: Citation, session: Session): boolean {
  return (
    !loc.cut &&
    session.vaults.read.includes(loc.vault) &&
    (!citation.vault || loc.vault === citation.vault) &&
    (!citation.choice ||
      (loc.vault === citation.choice.vault && loc.note === citation.choice.note)) &&
    !!loc.note &&
    (!citation.note.endsWith('.md') || loc.note === citation.note)
  );
}

// Identical observations share an ID, even when the surrounding decisions
// differ. Show the nearest nonblank line and decision on either side.
function linePreview(
  text: Map<number, string>,
  decisions: Set<number> | undefined,
  number: number,
  matches?: ReadonlyMap<number, ObsLine>,
): string {
  const raw = text.get(number)?.trim() ?? '';
  const cited = `Preview · Line ${String(number)} · ${raw}`;
  if (!decisions) return cited;
  const rows = [cited];
  for (const step of [-1, 1]) {
    let adjacent = true;
    for (let i = number + step; text.has(i); i += step) {
      // Keep context on this side of the next copy, even across pages.
      if (matches?.has(i)) break;
      const neighbor = text.get(i)?.trim();
      if (!neighbor) continue;
      if (adjacent || decisions.has(i))
        rows.push(`${step < 0 ? 'Above' : 'Below'} · Line ${String(i)} · ${neighbor}`);
      if (decisions.has(i)) break;
      adjacent = false;
    }
  }
  return rows.join('\n');
}

function provenance(row: ObsLine): string {
  return [
    row.write_id ? 'Write ID ' + row.write_id : 'Write ID unavailable',
    row.author.cut ? 'Author unavailable' : row.author.actor || 'Author unknown',
    row.written,
    row.provenance ?? 'No provenance tag',
  ]
    .filter(Boolean)
    .join(' · ');
}

// read may fall back to a case-insensitive title, even for a path. Check the
// returned identity and every span instead of accepting the nearest name.
export async function resolveCitation(
  api: ApiClient,
  session: Session,
  citation: Citation,
  signal: AbortSignal,
): Promise<Resolution> {
  const { note, vault, line } = citation;
  let args: ReadArgs = {
    note,
    ...(vault ? { vault } : {}),
    ...citation.choice,
    verbosity: 'detailed',
  };
  let first: NoteLoc | undefined;
  const text = new Map<number, string>();
  const decisions = new Set<number>();
  const matches = new Map<number, ObsLine>();
  let titleVerified = note.endsWith('.md');
  let earliest: number | undefined;
  let lastDecision = 0;
  try {
    // Bound the work one paste can trigger, even on a file of short lines.
    for (let span = 0; span < maxReads; span++) {
      const read = await api.call('read', args, { signal });
      const { loc, next } = read;
      if (
        signal.aborted ||
        read.cut ||
        typeof read.truncated !== 'boolean' ||
        (!read.truncated && next) ||
        !isNoteLoc(loc) ||
        !loc.checksum ||
        !inScope(loc, citation, session)
      )
        return { message: unavailable };
      // A whole note normally omits its range. Each requested span, including
      // the last, must account for the lines promised by the previous response.
      const range = loc.lines;
      if (range && (range[0] !== (args.lines?.[0] ?? 1) || range[1] < range[0]))
        return { message: unavailable };
      if (read.truncated) {
        if (
          !range ||
          !next ||
          next[0] !== range[1] + 1 ||
          next[1] < next[0] ||
          (args.lines && next[1] !== args.lines[1])
        )
          return { message: unavailable };
      } else if (args.lines && range?.[1] !== args.lines[1]) return { message: unavailable };
      first ??= loc;
      if (loc.vault !== first.vault || loc.note !== first.note || loc.checksum !== first.checksum)
        return { message: unavailable };
      const found = { vault: loc.vault, note: loc.note };
      // Sources contain plain text only. A detailed read omits lines for them
      // because no observation ID can refer to a line of source text.
      if (line && isSource(loc.note)) return { message: missing };
      const page = textByLine(read);
      if (range && page.size !== range[1] - range[0] + 1) return { message: unavailable };
      for (const [n, raw] of page) text.set(n, raw);
      if (!titleVerified) {
        // A heading or closed frontmatter can establish the title early. The
        // filename fallback is safe only once the whole note has been read.
        const front =
          text
            .get(1)
            ?.replace(/^\uFEFF+/, '')
            .trimEnd() === '---';
        if (!read.truncated || !front || parseFrontmatter([...text.values()]).lines) {
          const title = noteTitle(text, read.truncated ? '' : loc.note);
          if (title && title !== note) return { message: missing };
          titleVerified = title === note;
        }
      }
      if (line || citation.choice) {
        if (!read.lines && !isSource(loc.note)) return { message: unavailable };
        for (const row of read.lines ?? []) {
          if (
            row.cut ||
            row.loc.cut ||
            !row.loc.line_id ||
            row.loc.vault !== loc.vault ||
            row.loc.note !== loc.note ||
            row.loc.checksum !== loc.checksum
          )
            return { message: unavailable };
          const target = !line || row.loc.line_id === line;
          const decision = row.category === 'decision' || row.category === 'supersedes';
          const at = row.loc.lines;
          // An unrelated decision without a position can't supply context.
          if (!target && (!decision || (!at && !citation.choice))) continue;
          if (!at || at[0] !== at[1] || !Number.isSafeInteger(at[0]) || !page.get(at[0])?.trim())
            return { message: unavailable };
          if (target) {
            if (matches.has(at[0])) return { message: unavailable };
            matches.set(at[0], row);
            earliest = Math.min(earliest ?? at[0], at[0]);
          }
          if (decision) {
            decisions.add(at[0]);
            lastDecision = Math.max(lastDecision, at[0]);
          }
        }
      }
      // A line ID describes content. Even after a decision below it, a
      // later page can hold a second write. Only note previews may stop early.
      const lookingAhead =
        read.truncated &&
        (line !== undefined ||
          (citation.choice !== undefined &&
            !isSource(loc.note) &&
            (earliest === undefined || lastDecision <= earliest)));
      if (
        titleVerified &&
        (!line || matches.size > 0) &&
        (!lookingAhead || span + 1 === maxReads)
      ) {
        if (line && (matches.size > 1 || read.truncated)) {
          const occurrences = [...matches]
            .sort(([a], [b]) => a - b)
            .map(([number, row]) => ({
              number,
              writeId: row.write_id,
              provenance: provenance(row),
              preview: linePreview(text, decisions, number, matches),
            }));
          return {
            scope: found,
            checksum: loc.checksum,
            pointer: pointerText(note, line),
            occurrences,
            incomplete: read.truncated,
          };
        }
        let preview = citation.choice ? `Preview · ${note}` : undefined;
        if (earliest !== undefined) {
          preview = linePreview(text, citation.choice ? decisions : undefined, earliest);
          const row = matches.get(earliest);
          if (line && row) preview += '\n' + provenance(row);
        }
        if (lookingAhead && preview) preview += '\nMore context may follow. Preview limit reached.';
        return { found, checksum: loc.checksum, preview };
      }
      if (!read.truncated || !next) return { message: missing };
      args = { ...args, ...found, lines: next };
    }
    return { message: unavailable };
  } catch (error) {
    if (!first && !citation.choice && error instanceof ApiError && error.code === 'ambiguous') {
      const candidates = error.body?.error.candidates;
      if (candidates && !error.body.cut && !error.body.error.cut) {
        const choices = new Map<string, Target>();
        for (const loc of candidates) {
          if (isNoteLoc(loc) && inScope(loc, citation, session))
            choices.set(JSON.stringify([loc.vault, loc.note]), {
              vault: loc.vault,
              note: loc.note,
            });
        }
        if (choices.size) return { choices: [...choices.values()] };
      }
    }
    // not_found also covers a revoked vault or a note the server could not read.
    return { message: unavailable };
  }
}
