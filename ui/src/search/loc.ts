// Hit locations: a note, a code span, or a commit. Loc has no tag (generated.ts).

import type { CodeLoc, CommitLoc, Hit, Loc, NoteLoc } from '../api/generated';
import { textPlace } from '../provenance/model';

export function isNoteLoc(loc: Loc): loc is NoteLoc {
  return 'note' in loc;
}

export function isCodeLoc(loc: Loc): loc is CodeLoc {
  return 'path' in loc && 'repo' in loc;
}

export function isCommitLoc(loc: Loc): loc is CommitLoc {
  return 'repo' in loc && 'commit' in loc && !('path' in loc) && !('note' in loc);
}

export function hitTitle(hit: Hit): string {
  if (isNoteLoc(hit.loc)) {
    const name = hit.loc.note.split('/').pop() ?? hit.loc.note;
    return name.replace(/\.md$/i, '') || hit.loc.note;
  }
  if (isCodeLoc(hit.loc)) return hit.loc.path;
  if (isCommitLoc(hit.loc)) return hit.commit?.subject ?? hit.loc.commit.slice(0, 12);
  return 'Hit';
}

export function notePlace(vault: string, path: string): string {
  const folder = path.split('/').slice(0, -1).join('/');
  return folder ? `${vault} · ${folder}` : vault;
}

export function hitPlace(hit: Hit): string {
  if (isNoteLoc(hit.loc)) return notePlace(hit.loc.vault, hit.loc.note);
  if (isCodeLoc(hit.loc) || isCommitLoc(hit.loc)) return hit.loc.repo;
  return '';
}

export function inspectHref(hit: Hit, asOf: string): string | null {
  if (!isNoteLoc(hit.loc)) return null;
  const params = new URLSearchParams({ vault: hit.loc.vault, note: hit.loc.note });
  if (hit.loc.line_id) params.set('line', hit.loc.line_id);
  const at = textPlace(hit.loc);
  if (at) params.set('at', at);
  // Inspector accepts a date or an RFC 3339 time. A Search ref or commit stays off the link.
  if (/^\d{4}-\d{2}-\d{2}(?:$|T)/.test(asOf)) params.set('as_of', asOf);
  return `/inspect?${params.toString()}`;
}

export function noteKey(vault: string, note: string): string {
  return `${vault}\n${note}`;
}

export function isReadableHit(hit: Hit): hit is Hit & { loc: CodeLoc | CommitLoc } {
  return isCodeLoc(hit.loc) || isCommitLoc(hit.loc);
}
