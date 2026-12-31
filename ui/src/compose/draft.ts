// A composer's draft as plain data, and the pure rules over it (design spec 8.4): what
// the person may send, why the server would refuse it, the one `note_append` call it
// becomes, and the line the server will write. No React here, so every rule is tested
// on its own (draft.test.ts).
//
// The rules mirror what the server checks before it writes a line (contract 4.2, 4.3 and
// the validation of `note_append`), so a person learns of a mistake next to the field,
// before a round trip. The server stays the judge: whatever it refuses is shown too.

import type { NoteAppendArgs } from '../api/generated';
import type { ComposeKind, ComposeRequest } from '../provenance';
import { composeCategory, composeDraft, parseLine, pointerText } from '../provenance';

/** The most characters an observation's text may hold (tools-v2.json). */
export const MAX_TEXT = 2000;
/** The most characters of a title, type, source title or unsourced marker. */
export const MAX_FIELD = 500;
/** The most sources one observation cites. */
export const MAX_SOURCES = 20;

/** How the line shows it is not made up (spec 8.4, contract 4.2 "Evidence"). */
export type EvidenceMode = 'sources' | 'anchors' | 'unsourced';

export interface DraftSource {
  /** Stable across edits, for React keys and field ids. */
  key: string;
  /** Title or path of a note under the vault's `sources/`. */
  title: string;
  /** `m12`, a date, or `p.41`; empty for none. */
  at: string;
  /** Sent only when checked. A source copied from the original line starts unchecked. */
  checked: boolean;
  /** It came from the line being replaced or endorsed, so its title is not editable. */
  original: boolean;
}

/**
 * Whether the note written to exists: `existing` sends its checksum, `create` its title;
 * `unknown` until the lookup for the path in the field answers, `failed` if it could not.
 */
export type NoteMode = 'unknown' | 'existing' | 'create' | 'failed';

export interface Draft {
  kind: ComposeKind;
  vault: string;
  note: string;
  noteMode: NoteMode;
  /** The checksum of the note as last read in the write session. */
  checksum: string;
  /** For a new note: its title and frontmatter type. */
  title: string;
  type: string;
  category: string;
  text: string;
  evidence: EvidenceMode;
  sources: DraftSource[];
  unsourced: string;
  /** Optional dates, `YYYY`, `YYYY-MM` or `YYYY-MM-DD`; empty for none. */
  date: string;
  effectiveFrom: string;
  effectiveTo: string;
}

/** The fields a draft is checked on: each has a labelled control in the composer. */
export type DraftField =
  | 'vault'
  | 'note'
  | 'title'
  | 'type'
  | 'category'
  | 'text'
  | 'evidence'
  | 'sources'
  | 'unsourced'
  | 'date'
  | 'effectiveFrom'
  | 'effectiveTo';

export interface DraftProblem {
  field: DraftField;
  message: string;
  /** For a source: which one. */
  source?: string;
}

let nextKey = 0;
/** A fresh key for a source row. */
export function sourceKey(): string {
  nextKey += 1;
  return `source-${String(nextKey)}`;
}

/** An empty source row the person fills. */
export function blankSource(): DraftSource {
  return { key: sourceKey(), title: '', at: '', checked: true, original: false };
}

/**
 * The draft a composer opens with. Replace and Endorse write into the line's own note
 * with a fixed category; the original line's sources are offered unchecked, so the
 * person confirms each (spec 8.4). New starts empty, in the vault and note the
 * inspector was showing.
 */
export function initialDraft(request: ComposeRequest): Draft {
  const fromLine = request.kind !== 'new' ? request.line : undefined;
  const originalSources = (fromLine?.sources ?? []).map<DraftSource>((s) => ({
    key: sourceKey(),
    title: s.target,
    at: s.at ?? '',
    checked: false,
    original: true,
  }));
  const text = composeDraft(request);
  const hasAnchor = anchorsIn(text).length > 0;
  return {
    kind: request.kind,
    vault: request.vault,
    note: request.note,
    // A new observation's note is looked up in the write session before Append is offered.
    noteMode: request.kind === 'new' ? 'unknown' : 'existing',
    checksum: request.checksum,
    title: '',
    type: '',
    category: composeCategory(request.kind) ?? '',
    text,
    evidence: originalSources.length > 0 ? 'sources' : hasAnchor ? 'anchors' : 'sources',
    sources: originalSources.length > 0 ? originalSources : [blankSource()],
    unsourced: '',
    date: '',
    effectiveFrom: '',
    effectiveTo: '',
  };
}

// ---- reading the text ----

const ANCHOR = /code:\/\/\S+/g;
/** A `code://` anchor that pins a full commit (contract 4.3). */
const PINNED = /^code:\/\/\S+@(?:[0-9a-f]{40}|[0-9a-f]{64})$/;

/** The `code://` anchors written in a text, as typed (a trailing comma or stop dropped). */
export function anchorsIn(text: string): string[] {
  return [...text.matchAll(ANCHOR)].map((m) => m[0].replace(/[.,;:!?)]+$/, ''));
}

/** Whether a text points at a line, `[[<title>#^<line_id>]]`. */
export function pointsAt(text: string, title: string, lineId: string): boolean {
  return text.includes(pointerText(title, lineId));
}

/**
 * What the text holds that the server writes itself (contract 4.2), in the words the
 * person sees; undefined when it holds none. Provenance, stamp, citations, the
 * unsourced marker, `@effective` and the closing date each have their own field.
 */
export function serverToken(text: string): string | undefined {
  const parsed = parseLine(`- [probe] ${text}`);
  if (parsed.provenance || /(^|\s)#(stated|inferred|hunch)\b/.test(text)) {
    return 'a provenance tag: every line from this page is #stated, and the server writes the tag';
  }
  if (text.includes('(by:')) return 'a (by:…) stamp: the server writes who you are';
  if (text.includes('src:[[')) return 'a src: citation: add it under Evidence instead';
  if (/\(unsourced - owner fiat/.test(text)) {
    return 'an unsourced marker: choose Unsourced under Evidence instead';
  }
  if (text.includes('@effective')) return 'an @effective qualifier: use the Effective dates';
  if (parsed.date) return 'a closing (date): use the Observed date field';
  return undefined;
}

// ---- checking a draft ----

/** A text's length as the server counts it: in Unicode code points. */
export function textLength(text: string): number {
  return Array.from(text).length;
}

const DATE = /^\d{4}(?:-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?)?$/;
/** The longest note path the server takes, in UTF-8 bytes (`MAX_PATH_BYTES`). */
const MAX_PATH_BYTES = 1024;

/** True for a `YYYY-MM-DD` day the calendar has (the server refuses `2026-02-30`). */
function realDay(date: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return true;
  const [y, m, d] = date.split('-').map(Number);
  if (y === undefined || m === undefined || d === undefined) return false;
  const leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1] ?? 0;
  return d >= 1 && d <= days;
}

/**
 * The draft after a change, with the note looked up again when its vault or path moved:
 * until then nothing is sent with the old note's checksum or mode.
 */
export function withNoteChange(before: Draft, after: Draft): Draft {
  if (after.kind !== 'new') return after;
  if (after.vault === before.vault && after.note.trim() === before.note.trim()) return after;
  return {
    ...after,
    noteMode: 'unknown',
    checksum: '',
    // The same source title can name different documents in different vaults.
    sources: after.vault === before.vault ? after.sources : [blankSource()],
  };
}
const CATEGORY = /^[a-z][a-z0-9_-]*$/;
const AT = /^(?:m\d+|\d{4}-\d{2}-\d{2}|p\.\d+)$/;
/**
 * What the server refuses in a line (`unsafe_in_a_line`): control characters, line and
 * paragraph separators, text-direction marks and invisible spaces. Joiners (U+200C,
 * U+200D) are allowed: Persian, Indic scripts and emoji need them.
 */
const UNSAFE =
  // eslint-disable-next-line no-control-regex -- the server refuses control characters in a line
  /[\u0000-\u001f\u007f-\u009f\u2028\u2029\u200e\u200f\u202a-\u202e\u2066-\u2069\u200b\u2060\ufeff]/;
/** What the server refuses in a note path (`unsafe_in_a_path`): the above, and every look-alike space. */
const UNSAFE_PATH =
  // eslint-disable-next-line no-misleading-character-class -- each combining mark is refused on its own
  /[\u00a0\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2000-\u200f\u202f\u205f-\u206f\u3000\u3164\ufe00-\ufe0f\uffa0\u{e0000}-\u{e0fff}\\]/u;

/** A directory name as it looks: case folded, marks dropped (the server's skeleton, roughly). */
function skeleton(segment: string): string {
  return segment.toLowerCase().normalize('NFKD').replace(/\p{M}/gu, '');
}

/** The first day a date names, for comparing `YYYY`, `YYYY-MM` and `YYYY-MM-DD`. */
function firstDay(date: string): string {
  return date.length === 4 ? `${date}-01-01` : date.length === 7 ? `${date}-01` : date;
}

/** The sources the draft will send: checked, with a title. */
export function chosenSources(draft: Draft): DraftSource[] {
  if (draft.evidence !== 'sources') return [];
  return draft.sources.filter((s) => s.checked && s.title.trim() !== '');
}

/**
 * Why Append is held back for want of evidence (spec 8.4: until the line has a source,
 * a `code://` anchor, or an unsourced marker); undefined when it has evidence.
 */
export function missingEvidence(draft: Draft): string | undefined {
  const anchors = anchorsIn(draft.text).length;
  if (draft.evidence === 'unsourced') {
    return draft.unsourced.trim() === ''
      ? 'Say where the owner stated this, or choose another kind of evidence.'
      : undefined;
  }
  if (draft.evidence === 'anchors') {
    return anchors === 0 ? 'Write a code:// anchor into the text, or add a source.' : undefined;
  }
  if (chosenSources(draft).length > 0 || anchors > 0) return undefined;
  return draft.sources.some((s) => s.original && !s.checked)
    ? 'Confirm a source of the original line, add one, or mark the line unsourced.'
    : 'Add a source, a code:// anchor in the text, or an unsourced marker.';
}

/** A note path the server would refuse (`check_note_path`). */
function notePathProblem(path: string): string | undefined {
  const note = path.trim();
  if (note === '') return 'Give the note’s path in the vault, such as notes/refunds.md.';
  if (new TextEncoder().encode(note).length > MAX_PATH_BYTES) {
    return `A note path is at most ${String(MAX_PATH_BYTES)} bytes.`;
  }
  if (UNSAFE.test(note) || UNSAFE_PATH.test(note)) {
    return 'The path holds a backslash, a control character or an invisible character.';
  }
  if (note.startsWith('/')) return 'The path is relative to the vault: leave out the leading “/”.';
  const parts = note.split('/');
  if (parts.some((p) => p === '' || p === '.' || p === '..')) {
    return 'The path must stay inside the vault, with no “..”, “.” or empty part.';
  }
  if (parts.some((p) => p.startsWith('-'))) return 'No part of the path may start with “-”.';
  const file = parts[parts.length - 1] ?? '';
  const dirs = parts.slice(0, -1);
  if (!file.endsWith('.md') || file === '.md') return 'A note is a file whose name ends in .md.';
  if (dirs.some((d) => skeleton(d).startsWith('.'))) {
    return 'No folder of the path may start with a dot.';
  }
  if (dirs[0] !== undefined && skeleton(dirs[0]) === 'sources') {
    return 'Notes under sources/ are sources; write to a derived note.';
  }
  return undefined;
}

function dateProblem(label: string, value: string): string | undefined {
  if (value === '' || (DATE.test(value) && realDay(value))) return undefined;
  return `${label} is YYYY, YYYY-MM or YYYY-MM-DD, a day the calendar has.`;
}

/** The line a replacement or endorsement names: `[[<title>#^<lineId>]]`. */
export interface Target {
  title: string;
  lineId: string;
}

/** The pointer target of a request, when it acts on a line. */
export function targetOf(request: ComposeRequest): Target | undefined {
  const lineId = request.kind === 'new' ? undefined : request.line?.loc.line_id;
  return lineId ? { title: request.title, lineId } : undefined;
}

/**
 * Every reason the server would refuse the draft, field by field, in the order the
 * fields appear. Empty when it may be sent. `target` is the line replaced or endorsed.
 */
export function checkDraft(draft: Draft, target?: Target): DraftProblem[] {
  const problems: DraftProblem[] = [];
  const add = (field: DraftField, message: string, source?: string) => {
    problems.push(source === undefined ? { field, message } : { field, message, source });
  };

  if (draft.kind === 'new') {
    if (draft.vault === '') add('vault', 'Choose a vault you can write to.');
    const path = notePathProblem(draft.note);
    if (path) add('note', path);
    else if (draft.noteMode === 'unknown') add('note', 'Checking whether this note exists…');
    else if (draft.noteMode === 'failed') {
      add('note', 'Whether this note exists could not be checked: try again.');
    }
    if (draft.noteMode === 'create') {
      const t = draft.title.trim();
      if (t === '') add('title', 'A new note needs a title.');
      else if (textLength(t) > MAX_FIELD || UNSAFE.test(t)) {
        add('title', `A title is one line of at most ${String(MAX_FIELD)} characters.`);
      }
      const type = draft.type.trim();
      if (type !== '' && (textLength(type) > MAX_FIELD || UNSAFE.test(type))) {
        add('type', `A type is one line of at most ${String(MAX_FIELD)} characters.`);
      }
    }
    const category = draft.category.trim();
    if (category === '') add('category', 'Choose a category, such as fact or decision.');
    else if (!CATEGORY.test(category) || category === 'x') {
      add('category', 'A category is a lowercase word: letters, digits, “_” or “-”.');
    }
  }

  const text = draft.text.trim();
  if (text === '') add('text', 'Write what you observed.');
  else if (/[\r\n]/.test(draft.text)) add('text', 'An observation is one line.');
  else if (UNSAFE.test(draft.text)) {
    add('text', 'The text holds a control or invisible character; remove it.');
  } else if (textLength(text) > MAX_TEXT) {
    add('text', `The text is ${String(textLength(text))} characters; at most ${String(MAX_TEXT)}.`);
  } else {
    const token = serverToken(text);
    if (token) add('text', `Leave out ${token}.`);
    else if (target && !pointsAt(text, target.title, target.lineId)) {
      add('text', `Keep the pointer ${pointerText(target.title, target.lineId)} in the text.`);
    } else {
      const loose = anchorsIn(text).find((a) => !PINNED.test(a));
      if (loose)
        add('text', `The anchor ${loose} must pin a full commit id (40 or 64 hex digits).`);
    }
  }

  const missing = missingEvidence(draft);
  if (missing) add('evidence', missing);
  if (draft.evidence === 'sources') {
    const chosen = chosenSources(draft);
    if (chosen.length > MAX_SOURCES) {
      add('sources', `A line cites at most ${String(MAX_SOURCES)} sources.`);
    }
    const seen = new Set<string>();
    for (const s of chosen) {
      const t = s.title.trim();
      if (textLength(t) > MAX_FIELD || /[[\]|]/.test(t) || UNSAFE.test(t)) {
        add('sources', `Source “${t}”: a title or path without brackets or “|”.`, s.key);
      }
      if (s.at !== '' && !(AT.test(s.at.trim()) && realDay(s.at.trim()))) {
        add('sources', `Source “${t}”: the place is m<number>, YYYY-MM-DD or p.<number>.`, s.key);
      }
      const id = `${t}\n${s.at.trim()}`;
      if (seen.has(id)) add('sources', `Source “${t}” is cited twice at the same place.`, s.key);
      seen.add(id);
    }
  }
  if (draft.evidence === 'unsourced') {
    const where = draft.unsourced.trim();
    if (where !== '' && (where.length > MAX_FIELD || /[()[\]]/.test(where) || UNSAFE.test(where))) {
      add('unsourced', 'Say where it was said on one line, without brackets.');
    }
  }

  const date = dateProblem('The observed date', draft.date.trim());
  if (date) add('date', date);
  const from = draft.effectiveFrom.trim();
  const to = draft.effectiveTo.trim();
  const fromProblem = dateProblem('Effective from', from);
  const toProblem = dateProblem('Effective to', to);
  if (fromProblem) add('effectiveFrom', fromProblem);
  if (toProblem) add('effectiveTo', toProblem);
  if (!fromProblem && !toProblem && to !== '') {
    if (from === '') add('effectiveFrom', 'Effective to needs Effective from.');
    else if (firstDay(to) <= firstDay(from)) {
      add('effectiveTo', 'Effective to is exclusive and must be later than Effective from.');
    }
  }
  return problems;
}

// ---- the call ----

/**
 * The one `note_append` call a draft becomes. Always `provenance: "stated"`, never a
 * `model`, and the note's checksum when it exists (spec 8.4, 17): the UI writes only as
 * the signed-in person, and the server stamps who that is.
 */
export function appendArgs(draft: Draft): NoteAppendArgs {
  const args: NoteAppendArgs = {
    vault: draft.vault,
    note: draft.note.trim(),
    observations: [draftObservation(draft)],
    verbosity: 'detailed',
  };
  if (draft.noteMode === 'create') {
    args.title = draft.title.trim();
    if (draft.type.trim() !== '') args.type = draft.type.trim();
  } else {
    args.expected_checksum = draft.checksum;
  }
  return args;
}

function draftObservation(draft: Draft) {
  const sources = chosenSources(draft).map((s) => {
    const at = s.at.trim();
    return at === '' ? { title: s.title.trim() } : { title: s.title.trim(), at };
  });
  const observation: NonNullable<NoteAppendArgs['observations']>[number] = {
    category: draft.category.trim(),
    text: draft.text.trim(),
    provenance: 'stated',
  };
  if (sources.length > 0) observation.sources = sources;
  if (draft.evidence === 'unsourced') observation.unsourced = draft.unsourced.trim();
  if (draft.date.trim() !== '') observation.date = draft.date.trim();
  if (draft.effectiveFrom.trim() !== '') observation.effective_from = draft.effectiveFrom.trim();
  if (draft.effectiveTo.trim() !== '') observation.effective_to = draft.effectiveTo.trim();

  return observation;
}

/**
 * The line the server will write, in canonical order (contract 4.2), with the stamp as
 * "you today" because the server writes the stamp, and the observation date as "today"
 * when the person gave none.
 */
export function previewLine(draft: Draft): string {
  return observationLine(draftObservation(draft), '(by:you today)', 'today');
}

/** Use the sent fields and the recorded stamp to check a lost reply. */
export function observationLine(
  observation: NonNullable<NoteAppendArgs['observations']>[number],
  stamp: string,
  today: string,
): string {
  const { category, effective_from: from, effective_to: to } = observation;
  const parts = [`- [${category || '…'}]`];
  if (from && to) parts.push(`@effective[${from},${to})`);
  else if (from) parts.push(`@effective:${from}`);
  parts.push(observation.text || '…');
  parts.push(`#${observation.provenance}`, stamp);
  for (const s of observation.sources ?? []) {
    const at = s.at ?? '';
    parts.push(
      `src:[[${s.title.trim()}]]${at === '' ? '' : at.startsWith('p.') ? ` ${at}` : ` @${at}`}`,
    );
  }
  if (observation.unsourced) {
    parts.push(`(unsourced - owner fiat, ${observation.unsourced})`);
  }
  parts.push(`(${observation.date ?? today})`);
  return parts.join(' ');
}
