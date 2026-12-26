import { ApiError, type ApiClient } from '../api/client';
import type { NoteLoc, ReadArgs, Session } from '../api/generated';
import { noteTitle, textByLine } from '../provenance/note';
import { parseTypedQuery } from '../search/grammar';
import { isNoteLoc } from '../search/loc';

export type Citation = {
  vault: string | undefined;
  note: string;
  line: string | undefined;
  choice?: Target;
};

type Target = Pick<NoteLoc, 'vault' | 'note'>;
export type Resolution = { found: Target } | { choices: Target[] } | { message: string };

export const unavailable = 'Could not verify this citation. Check access or try again later.';
const missing = 'No exact match in readable notes. Check the vault, path and line ID.';

// Reserve the contract's vault prefixes even when the session cannot read them.
// Otherwise team/other/a.md could silently become a path in a different vault.
const prefix = /^(org|(?:team|person|agent)\/[^/:]+)[/:]/;

export function parseCitation(query: string, session: Session): Citation | string | null {
  const text = query.trim();
  const wiki = text.startsWith('[[');
  const malformed =
    'Use a note path or [[Title]], optionally followed inside the reference by #^ and 12 hex digits.';
  if (!wiki && !text.includes('#^')) {
    if (!/\.md(?:#|$)/.test(text)) return null;
    // In particular, path:foo.md and vault:org foo.md are ordinary search facets.
    if (parseTypedQuery(text).q !== text.split(/\s+/).join(' ')) return null;
  }
  if (wiki && !text.endsWith(']]')) return malformed;
  const inner = wiki ? text.slice(2, -2) : text;
  const [name, anchor, extra] = inner.split('#');
  if (!name || extra !== undefined || (anchor !== undefined && !/^\^[a-fA-F0-9]{12}$/.test(anchor)))
    return malformed;
  const vault =
    prefix.exec(name)?.[1] ??
    session.vaults.read.find((v) => name.startsWith(v + '/') || name.startsWith(v + ':'));
  const note = vault ? name.slice(vault.length + 1) : name;
  if (
    /[:\\?#[\]|\p{Cc}]/u.test(note) ||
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
  const titleText = new Map<number, string>();
  let matched = !line;
  try {
    // Bound the work one paste can trigger, even on a file of short lines.
    for (let span = 0; span < 25; span++) {
      const read = await api.call('read', args, { signal });
      const { loc, next } = read;
      if (signal.aborted || read.cut || !isNoteLoc(loc) || !inScope(loc, citation, session))
        return { message: unavailable };
      first ??= loc;
      if (loc.vault !== first.vault || loc.note !== first.note || loc.checksum !== first.checksum)
        return { message: unavailable };
      const found = { vault: loc.vault, note: loc.note };
      const byTitle = note !== loc.note;
      if (byTitle) {
        for (const [n, text] of textByLine(read)) titleText.set(n, text);
        if (!read.truncated && noteTitle(titleText, loc.note) !== note) return { message: missing };
      }
      if (
        line &&
        (!read.lines ||
          read.lines.some(
            (row) =>
              row.cut ||
              row.loc.cut ||
              row.loc.vault !== loc.vault ||
              row.loc.note !== loc.note ||
              row.loc.checksum !== loc.checksum,
          ))
      )
        return { message: unavailable };
      if (read.lines?.some((row) => row.loc.line_id === line)) matched = true;
      if (matched && (!byTitle || !read.truncated)) return { found };
      if (!read.truncated) return { message: missing };
      if (!next || !loc.lines || next[0] !== loc.lines[1] + 1 || next[0] <= (args.lines?.[0] ?? 1))
        return { message: unavailable };
      args = { ...args, ...found, lines: next };
    }
    return { message: unavailable };
  } catch (error) {
    if (!first && !citation.choice && error instanceof ApiError && error.code === 'ambiguous') {
      const candidates = error.body?.error.candidates;
      if (candidates && !error.body.cut && !error.body.error.cut) {
        const choices = candidates
          .filter(isNoteLoc)
          .filter((loc) => inScope(loc, citation, session))
          .map(({ vault, note }) => ({ vault, note }));
        if (choices.length) return { choices };
      }
    }
    // not_found also covers a revoked vault or a note the server could not read.
    return { message: unavailable };
  }
}
