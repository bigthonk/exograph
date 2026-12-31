// The words, orderings and parsing every view shares about a note line: its provenance,
// its author, its code anchors' drift, and the line's own text (contract 4.2 to 4.4,
// design spec sections 8.3, 8.4 and 11). Pure functions, no React: the atlas, search,
// the composers and the inspector all read lines the same way.

import type { Author, AuthorKind, By, CodeLoc, Drift, NoteLoc, Provenance } from '../api/generated';

// ---- provenance ----

/** The three tags a line may carry, in the order the UI lists them. */
export const PROVENANCES = ['stated', 'inferred', 'hunch'] as const;
export type ProvenanceTag = (typeof PROVENANCES)[number];

/** The word a provenance chip shows: a tag, or "no provenance tag" (spec 11). */
export function provenanceLabel(provenance: Provenance | undefined): string {
  return provenance ?? 'no provenance tag';
}

/** The tag as written on a line: `#stated`. */
export function provenanceToken(provenance: ProvenanceTag): string {
  return `#${provenance}`;
}

/**
 * The label of the one replacement action (spec 8.3, 8.5): Supersede on an `#inferred`
 * or `#hunch` line, Correct otherwise, including a line with no tag.
 */
export function replacementAction(provenance: Provenance | undefined): 'Supersede' | 'Correct' {
  return provenance === 'inferred' || provenance === 'hunch' ? 'Supersede' : 'Correct';
}

// ---- authors ----

/** `person:ada` → `ada`; `agent:cursor-ada` → `cursor-ada`. */
export function identityName(identity: string): string {
  const colon = identity.indexOf(':');
  return colon > 0 ? identity.slice(colon + 1) : identity;
}

/** Whether an identity is a person (`person:<name>`). */
export function isPerson(identity: string): boolean {
  return identity.startsWith('person:');
}

/** The word for an author kind: "human" or "AI" (spec 11), "mixed", "unknown". */
export function authorKindLabel(kind: AuthorKind): string {
  return kind === 'ai' ? 'AI' : kind;
}

/**
 * The person an agent acted for, when the author's chain names one other than the
 * actor: the "for <person>" of an author chip (spec 8.3). Undefined for a person
 * writing as themselves, and for an agent acting for no person.
 */
export function actingFor(author: Pick<Author, 'actor' | 'chain'>): string | undefined {
  return author.chain.find((identity) => identity !== author.actor && isPerson(identity));
}

/** The shape an author is drawn with (spec 8.1): circle, diamond, or hexagon. */
export type AuthorShape = 'human' | 'ai' | 'ai-for-person';

export function authorShape(author: Pick<Author, 'actor' | 'chain' | 'kind'> | By): AuthorShape {
  if (author.kind === 'human') return 'human';
  if ('chain' in author && actingFor(author)) return 'ai-for-person';
  return 'ai';
}

/** The accessible description of an author: its kind, actor, and whom it acted for. */
export function authorDescription(author: Pick<Author, 'actor' | 'chain' | 'kind'> | By): string {
  const parts = [authorKindLabel(author.kind), identityName(author.actor)];
  if ('chain' in author) {
    const principal = actingFor(author);
    if (principal) parts.push(`for ${identityName(principal)}`);
    if (author.chain.length > 1) parts.push(`chain ${author.chain.join(' → ')}`);
  }
  return parts.join(', ');
}

// ---- drift ----

export type DriftState = Drift['drift'];

/** Worst first: what a line's mark shows when its anchors disagree. */
const DRIFT_RANK: Record<DriftState, number> = { gone: 3, changed: 2, unresolved: 1, none: 0 };

/** The worst drift among a line's anchors, or undefined when it has none. */
export function worstDrift(anchors: readonly Pick<Drift, 'drift'>[]): DriftState | undefined {
  let worst: DriftState | undefined;
  for (const { drift } of anchors) {
    if (worst === undefined || DRIFT_RANK[drift] > DRIFT_RANK[worst]) worst = drift;
  }
  return worst;
}

/** Whether any anchor has drifted: changed, gone or unresolved (the search drift facet). */
export function hasDrift(anchors: readonly Pick<Drift, 'drift'>[]): boolean {
  return anchors.some((a) => a.drift !== 'none');
}

/** The accessible name of a drift mark (spec 11). */
export function driftLabel(drift: DriftState): string {
  return drift === 'none' ? 'Code anchor unchanged' : `Code anchor ${drift}`;
}

/** The one word a drift chip shows. */
export function driftWord(drift: DriftState): string {
  return drift === 'none' ? 'unchanged' : drift;
}

// ---- defects, supersession ----

/**
 * A defect (contract 4.2, spec 8.2, 8.5): a line with no provenance tag, or with no
 * evidence at all: no source, no code anchor, no unsourced marker.
 */
/** The fields of a line the defect rule reads. */
export interface DefectFields {
  provenance: Provenance;
  sources: readonly unknown[];
  anchors: readonly unknown[];
  unsourced?: string | undefined;
}

export function isDefect(line: DefectFields): boolean {
  return (
    line.provenance === null ||
    (line.sources.length === 0 && line.anchors.length === 0 && line.unsourced === undefined)
  );
}

/** Why a line is a defect, in the inbox's words; undefined when it is not one. */
export function defectReason(line: DefectFields): string | undefined {
  if (line.provenance === null) return 'no provenance tag';
  if (isDefect(line)) return 'no evidence';
  return undefined;
}

/** Whether later lines supersede this one. */
export function isSuperseded(line: { superseded_by?: readonly NoteLoc[] | undefined }): boolean {
  return (line.superseded_by?.length ?? 0) > 0;
}

/**
 * Whether a line holds on `date` (valid time, spec 8.1): its `valid` range, from
 * inclusive and to exclusive, contains the day. `date` may be a day or an RFC 3339
 * time. A line the server gave no range is kept: nothing says it does not hold.
 */
export function holdsOn(line: { valid?: { from: string; to?: string } | undefined }, date: string) {
  const day = date.slice(0, 10);
  if (!line.valid) return true;
  return line.valid.from <= day && (line.valid.to === undefined || day < line.valid.to);
}

/** The fields of a line that say when it was replaced, or will be. */
export interface ReplacedFields {
  superseded_by?: readonly NoteLoc[] | undefined;
  valid?: { from: string; to?: string } | undefined;
}

/** What is known of a line besides its record: its text, and when lines that replace it start. */
export interface KnownOfLine {
  raw?: string | undefined;
  startOf?: ((loc: NoteLoc) => string | undefined) | undefined;
}

/** One line that replaces another, as of a day. */
export interface ReplacementOn {
  loc: NoteLoc;
  /** False while it starts on a later day: until then the line it replaces still holds. */
  started: boolean;
  /** The day it starts, when that is known of this replacement and not only of the first. */
  from: string | undefined;
}

/**
 * The lines that replace `line`, and whether each had started by `date` (a day or an RFC
 * 3339 time). `superseded_by` names a replacement whatever its date (contract 4.4), so a
 * line replaced only after the day a view shows still held then (spec 8.1). A view that
 * shows now gives today (`currentDay`). Without a date, as when `as_of` names a commit,
 * every replacement counts as started.
 *
 * A replacement counts from the day its line starts to hold: `startOf` gives it when the
 * caller knows that line (a line of the same note, say). Otherwise the end of `line`
 * tells, unless that end may be its own (`firstReplacementStart`). With neither, it
 * counts as started.
 */
export function replacementsOn(
  line: ReplacedFields,
  date: string | undefined,
  known: KnownOfLine = {},
): ReplacementOn[] {
  const by = line.superseded_by ?? [];
  const first = firstReplacementStart(line, known.raw);
  return by.map((loc) => {
    const own = known.startOf?.(loc);
    return {
      loc,
      started: startedBy(own ?? first, date),
      from: own ?? (by.length === 1 ? first : undefined),
    };
  });
}

/**
 * The end of `line` where the server set it because its first replacement starts then, and
 * not one of the line's own (contract 4.2). The text tells which it is; without the text, an
 * end that leaves the line no day cannot be its own.
 */
export function firstReplacementStart(
  { valid, superseded_by }: ReplacedFields,
  raw: string | undefined,
): string | undefined {
  if (!superseded_by?.length || valid?.to === undefined) return undefined;
  const own =
    raw === undefined ? valid.to > valid.from : parseLine(raw).effective?.to !== undefined;
  return own ? undefined : valid.to;
}

/** What is not known to come later has started. */
function startedBy(start: string | undefined, date: string | undefined): boolean {
  return date === undefined || start === undefined || start.slice(0, 10) <= date.slice(0, 10);
}

/**
 * How many lines had replaced `line` by `date`, by the rule of `replacementsOn`. At least
 * one when the first replacement has started, though the byte cap may have left it out of
 * `superseded_by`.
 */
export function replacedCount(
  line: ReplacedFields,
  date?: string,
  known: KnownOfLine = {},
): number {
  const started = replacementsOn(line, date, known).filter((by) => by.started).length;
  const first = firstReplacementStart(line, known.raw);
  return started === 0 && first !== undefined && startedBy(first, date) ? 1 : started;
}

/** The first file line of a line's span, if the server gave one. */
export function lineNumber(loc: Pick<NoteLoc, 'lines'>): number | undefined {
  return loc.lines?.[0];
}

/** A note checksum shown short: `sha256:ab12cd34…`. */
export function shortChecksum(checksum: string): string {
  const hex = checksum.startsWith('sha256:') ? checksum.slice(7) : checksum;
  return `sha256:${hex.slice(0, 8)}…`;
}

/** A note as a reader knows it: its file name without the folder or `.md`. */
export function noteName(loc: { note: string }): string {
  return (loc.note.split('/').pop() ?? loc.note).replace(/\.md$/i, '');
}

/** A note path or citation target as the server compares them: no `./`, `/` or `.md`. */
export function barePath(target: string): string {
  return target
    .trim()
    .replace(/^\.?\//, '')
    .replace(/\.md$/i, '');
}

// ---- the text of an observation line (contract 4.2) ----

/** One observation line, split into the tokens of contract 4.2. */
export interface ParsedLine {
  /** `[decision]` → `decision`; undefined for a line that is not an observation. */
  category: string | undefined;
  /** `@effective:2026-06-10` or `@effective[2026-06-10,2026-07-27)`. */
  effective: { from: string; to?: string } | undefined;
  /** The words of the line: anchors and wiki links kept, every other token removed. */
  body: string;
  provenance: ProvenanceTag | undefined;
  /** `(by:<name>[@<id>] <date>)`. */
  stamp: { name: string; id?: string; date: string } | undefined;
  sources: { target: string; at?: string }[];
  /** The where of `(unsourced - owner fiat, <where>)`. */
  unsourced: string | undefined;
  /** The trailing `(<date>)`. */
  date: string | undefined;
}

const DATE = String.raw`\d{4}(?:-\d{2}(?:-\d{2})?)?`;
// The patterns of the server's own line reader (src/vault/parse.rs).
const EFFECTIVE = new RegExp(
  String.raw`@effective(?::(${DATE})\b|\[(${DATE}),[ \t]*(${DATE})?\))`,
  'g',
);
const PROVENANCE_TOKEN = /(?<=^|\s)#(stated|inferred|hunch)(?![\p{L}\p{N}_-])/gu;
const STAMP = new RegExp(
  String.raw`\(by:([a-z0-9][A-Za-z0-9-]*)(?:@([0-9a-f]{8}))? (${DATE})\)`,
  'g',
);
// What may follow a citation's link: a minute, a date, or a page.
const SOURCE_AT = new RegExp(String.raw`^(?: @(m\d+)\b| @(${DATE})\b| (p\.\d+)\b)`);
const UNSOURCED = /\(unsourced - owner fiat, ([^)]*)\)/g;
const OBS_DATE = new RegExp(String.raw`\((${DATE})\)$`);
const WIKI_TOKEN = /\[\[[^[\]]+\]\]/g;

/**
 * Where an observation's text starts: after `- [<category>] `. `[ ]`, `[x]` and `[-]`
 * are checkboxes, not categories, and a category with no text after it is no
 * observation (contract 4.2).
 */
function observationHead(raw: string): { category: string; start: number } | undefined {
  const indent = raw.length - raw.trimStart().length;
  if (!raw.startsWith('- [', indent)) return undefined;
  const close = raw.indexOf(']', indent + 3);
  if (close < 0) return undefined;
  const category = raw.slice(indent + 3, close);
  if (category.trim() === '' || category === 'x' || category === 'X' || category === '-') {
    return undefined;
  }
  const after = raw.slice(close + 1);
  if (!after.startsWith(' ') || after.trim() === '') return undefined;
  return { category, start: close + 2 };
}

/**
 * A real date in one of the three forms of a note line: `YYYY`, `YYYY-MM` or
 * `YYYY-MM-DD` (the server's `NoteDate::parse`); `2026-13` and `2026-02-30` are not.
 */
export function isNoteDate(text: string): boolean {
  const m = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(text);
  if (!m) return false;
  const year = Number(m[1]);
  if (m[2] === undefined) return true;
  const month = Number(m[2]);
  if (month < 1 || month > 12) return false;
  if (m[3] === undefined) return true;
  const day = Number(m[3]);
  const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1] ?? 0;
  return day >= 1 && day <= days;
}

/**
 * The note and optional line a wiki link names, as the server reads it.
 * The text after `|` is only a label.
 */
export function linkTarget(inner: string): { title: string; lineId?: string } {
  const target = (inner.split('|')[0] ?? '').trim();
  const hash = target.lastIndexOf('#^');
  return hash >= 0 && /^[0-9a-f]{12}$/.test(target.slice(hash + 2))
    ? { title: target.slice(0, hash).trim(), lineId: target.slice(hash + 2) }
    : { title: target };
}

/**
 * Where the `code://` anchors of a line are, as the server finds them (contract 4.3,
 * src/vault/anchor.rs): a `code://` not glued to a letter or digit, its token running to
 * the next whitespace, ending with the commit after the token's last `@` followed by 7
 * to 64 lowercase hex digits. Start and end offsets, left to right.
 */
export function anchorSpans(text: string): Array<[number, number]> {
  const spans: Array<[number, number]> = [];
  for (let pos = text.indexOf('code://'); pos >= 0; pos = text.indexOf('code://', pos + 1)) {
    const last = spans[spans.length - 1];
    if (last && pos < last[1]) continue;
    if (/[\p{L}\p{N}]$/u.test(text.slice(0, pos))) continue;
    const start = pos + 'code://'.length;
    const rest = text.slice(start);
    const token = rest.slice(0, rest.search(/\s/) < 0 ? rest.length : rest.search(/\s/));
    let marker: { at: number; digits: number } | undefined;
    for (let at = token.lastIndexOf('@'); at >= 0; at = token.lastIndexOf('@', at - 1)) {
      const digits = /^[0-9a-f]*/.exec(token.slice(at + 1))?.[0].length ?? 0;
      if (digits >= 7) {
        marker = { at, digits };
        break;
      }
      if (at === 0) break;
    }
    if (!marker || marker.digits > 64) continue;
    const location = token.slice(0, marker.at).split('#')[0] ?? '';
    if (location === '' || location.split('/').some((segment) => segment === '')) continue;
    spans.push([pos, start + marker.at + 1 + marker.digits]);
  }
  return spans;
}

/** `text` with `spans` blanked to spaces, as the server masks them. */
function blankSpans(text: string, spans: ReadonlyArray<readonly [number, number]>): string {
  let out = text;
  for (const [start, end] of spans) {
    out = out.slice(0, start) + ' '.repeat(end - start) + out.slice(end);
  }
  return out;
}

/**
 * Splits one raw note line into its tokens, as the server reads them: by token, in any
 * order; where a once-per-line token (provenance, stamp, `@effective`, the unsourced
 * marker) repeats, the last counts; nothing inside a `code://` anchor or a wiki link is
 * read as a token (contract 4.2). `body` is what the line says: the text with the
 * category, every `@effective`, provenance tag, stamp, `src:` citation with its
 * locator, unsourced marker and the trailing observation date removed, and `code://`
 * anchors and wiki links kept. A correction draft also drops earlier replacement
 * pointers (spec 8.4).
 */
export function parseLine(raw: string): ParsedLine {
  return parseObservation(raw);
}

/** Original wiki targets outside metadata, before the display body collapses whitespace. */
export function lineLinks(raw: string) {
  const links: string[] = [];
  parseObservation(raw, links);
  return links;
}

function parseObservation(raw: string, targets?: string[]): ParsedLine {
  const head = observationHead(raw);
  const rest = (head ? raw.slice(head.start) : raw.replace(/^\s*-\s+/, '')).trimEnd();

  // As the server reads a line: anchors first; then each wiki link that overlaps no
  // anchor and names a note, where `src:` right before it (not glued to a word) makes
  // it a citation with an optional locator after it. Anchors and links are then
  // blanked, so a `#stated` or `(by:…)` inside one is not read as a token.
  const remove: Array<[number, number]> = [];
  const sources: ParsedLine['sources'] = [];
  const anchors = anchorSpans(rest);
  const links: Array<[number, number]> = [];
  const overlaps = (start: number, end: number, span: readonly [number, number] | undefined) =>
    span !== undefined && start < span[1] && end > span[0];
  for (const m of rest.matchAll(WIKI_TOKEN)) {
    let start = m.index;
    let end = start + m[0].length;
    if (anchors.some((span) => overlaps(start, end, span))) continue;
    if (overlaps(start, end, links[links.length - 1])) continue;
    const { title: target } = linkTarget(m[0].slice(2, -2));
    if (!target) continue;
    const before = rest.slice(0, start);
    if (before.endsWith('src:') && !/[\p{L}\p{N}_]$/u.test(before.slice(0, -4))) {
      start -= 4;
      let locator = SOURCE_AT.exec(rest.slice(end));
      // A locator with an impossible date is no locator.
      if (locator?.[2] !== undefined && !isNoteDate(locator[2])) locator = null;
      const at = locator?.[1] ?? locator?.[2] ?? locator?.[3];
      if (locator) end += locator[0].length;
      sources.push({ target, ...(at ? { at } : {}) });
      remove.push([start, end]);
    }
    links.push([start, end]);
  }
  const masked = blankSpans(rest, [...anchors, ...links]);

  // Every match of a token whose dates are real is read and removed; a match with an
  // impossible date stays text, as on the server, and never hides an earlier good one.
  const all = (pattern: RegExp, valid: (m: RegExpExecArray) => boolean = () => true) => {
    const found = [...masked.matchAll(pattern)].filter(valid);
    for (const m of found) remove.push([m.index, m.index + m[0].length]);
    return found;
  };
  const effectives = all(EFFECTIVE, (m) =>
    [m[1], m[2], m[3]].every((d) => d === undefined || isNoteDate(d)),
  );
  const provenances = all(PROVENANCE_TOKEN);
  const stamps = all(STAMP, (m) => isNoteDate(m[3] ?? ''));
  const unsourceds = all(UNSOURCED, (m) => (m[1] ?? '').trim() !== '');
  const dateMatch = OBS_DATE.exec(masked.trimEnd());
  if (dateMatch && isNoteDate(dateMatch[1] ?? '')) {
    remove.push([dateMatch.index, dateMatch.index + dateMatch[0].length]);
  }

  const lastEffective = effectives[effectives.length - 1];
  const effectiveFrom = lastEffective?.[1] ?? lastEffective?.[2];
  const effective = effectiveFrom
    ? { from: effectiveFrom, ...(lastEffective?.[3] ? { to: lastEffective[3] } : {}) }
    : undefined;
  const lastStamp = stamps[stamps.length - 1];
  const stamp =
    lastStamp?.[1] && lastStamp[3]
      ? { name: lastStamp[1], date: lastStamp[3], ...(lastStamp[2] ? { id: lastStamp[2] } : {}) }
      : undefined;

  remove.sort((x, y) => x[0] - y[0]);
  if (targets) {
    // Both lists are in source order. Exclude citations and links inside removed marks.
    let i = 0;
    for (const [start, end] of links) {
      while ((remove[i]?.[1] ?? Infinity) <= start) i++;
      if (!overlaps(start, end, remove[i])) targets.push(rest.slice(start + 2, end - 2));
    }
  }
  let body = '';
  let at = 0;
  for (const [start, end] of remove) {
    if (start > at) body += rest.slice(at, start);
    at = Math.max(at, end);
  }
  body += rest.slice(at);

  return {
    category: head?.category,
    effective,
    body: body.replace(/\s+/g, ' ').trim(),
    provenance: provenances[provenances.length - 1]?.[1] as ProvenanceTag | undefined,
    stamp,
    sources,
    unsourced: unsourceds[unsourceds.length - 1]?.[1]?.trim(),
    date: dateMatch && isNoteDate(dateMatch[1] ?? '') ? dateMatch[1] : undefined,
  };
}

/** The words of a line, as `parseLine(raw).body`, including any pointers. */
export function lineBody(raw: string): string {
  return parseLine(raw).body;
}

/** A pointer at one line, `[[<Note Title>#^<line_id>]]` (contract 4.4). */
export function pointerText(noteTitle: string, lineId: string): string {
  return `[[${noteTitle}#^${lineId}]]`;
}

/** A relation line, `- depends_on [[Claims Intake]]` (contract 4.2). */
const RELATION = /^\s*- ([a-z][A-Za-z0-9_]*) \[\[([^[\]]+)\]\]/;

/** The type and target of a relation line; the target named as the server names a link's. */
export function parseRelation(raw: string): { type: string; target: string } | undefined {
  const match = RELATION.exec(raw);
  const { title: target } = linkTarget(match?.[2] ?? '');
  return match?.[1] && target ? { type: match[1], target } : undefined;
}

/**
 * The parts of a line's text to draw: plain runs, `code://` anchors and wiki links.
 * Anchors are shown as plain text in a line row (spec 8.3) but set apart, so a reader
 * sees where the code reference is.
 */
export type TextPart =
  | { kind: 'text'; text: string }
  | { kind: 'anchor'; text: string }
  | { kind: 'link'; text: string; target: string };

export function textParts(text: string): TextPart[] {
  const anchors = anchorSpans(text);
  const spans: Array<{ start: number; end: number; part: TextPart }> = anchors.map(
    ([start, end]) => ({ start, end, part: { kind: 'anchor', text: text.slice(start, end) } }),
  );
  // Wiki links that overlap no anchor.
  for (const m of text.matchAll(WIKI_TOKEN)) {
    const end = m.index + m[0].length;
    if (anchors.some(([s, e]) => m.index < e && end > s)) continue;
    spans.push({
      start: m.index,
      end,
      part: { kind: 'link', text: m[0], target: m[0].slice(2, -2) },
    });
  }
  spans.sort((a, b) => a.start - b.start);
  const parts: TextPart[] = [];
  let at = 0;
  for (const { start, end, part } of spans) {
    if (start > at) parts.push({ kind: 'text', text: text.slice(at, start) });
    parts.push(part);
    at = end;
  }
  if (at < text.length) parts.push({ kind: 'text', text: text.slice(at) });
  return parts;
}

// ---- where a line is shown ----

/** What `/inspect` shows (spec 2): a note of a vault, a line of it, at a date. */
export interface InspectTarget {
  vault?: string | undefined;
  note: string;
  line?: string | undefined;
  /** A place in its text that is no observation, as `textPlace` writes it. */
  at?: string | undefined;
  as_of?: string | undefined;
}

/**
 * A line of a note's file that has no id, such as a line of a source, as the address
 * holds it: its number, and the start of the checksum of the version it was found in,
 * since another version may have other words there. Undefined for an observation, which
 * its id names, and for a hit that is on no line (a title).
 */
export function textPlace(
  loc: Pick<NoteLoc, 'checksum' | 'lines' | 'line_id'>,
): string | undefined {
  const number = lineNumber(loc);
  if (loc.line_id !== undefined || number === undefined || number < 1) return undefined;
  return `${String(number)}.${versionOf(loc.checksum)}`;
}

/** The line and the version `textPlace` wrote; undefined for anything else. */
export function parseTextPlace(value: string): { number: number; version: string } | undefined {
  const match = /^([1-9]\d{0,9})\.([0-9a-f]{8})$/.exec(value);
  return match?.[1] && match[2] ? { number: Number(match[1]), version: match[2] } : undefined;
}

/** The start of a note checksum, enough to tell two versions of one note apart. */
export function versionOf(checksum: string): string {
  return checksum.replace(/^sha256:/, '').slice(0, 8);
}

/**
 * The Inspector's address for a note or one of its lines. Every view that opens a line
 * (atlas, search, activity, review) builds it here, so the parameters stay one shape.
 * `vault` is always sent when known: one path in two vaults is two notes (spec 2).
 */
export function inspectHref(target: InspectTarget): string {
  const params = new URLSearchParams();
  if (target.vault) params.set('vault', target.vault);
  params.set('note', target.note);
  if (target.line) params.set('line', target.line);
  if (target.at) params.set('at', target.at);
  if (target.as_of) params.set('as_of', target.as_of);
  return `/inspect?${params.toString()}`;
}

/** The Inspector's address for one line, from where the server located it. */
export function inspectLineHref(loc: Pick<NoteLoc, 'vault' | 'note' | 'line_id'>, asOf?: string) {
  return inspectHref({ vault: loc.vault, note: loc.note, line: loc.line_id, as_of: asOf });
}

/**
 * The Inspector's code reader for a `code://` anchor (spec 8.2, 13.15). `asOf` is kept
 * on the address, so a note opened from the reader shows the same day.
 */
export function codeReaderHref(anchor: string, asOf?: string): string {
  return `/inspect?${new URLSearchParams(asOf ? { anchor, as_of: asOf } : { anchor }).toString()}`;
}

/** The parts of a `code://` anchor a reader shows before the server answers. */
export function describeAnchor(
  anchor: string,
): { place: string; fragment?: string; commit: string } | undefined {
  const match = /^code:\/\/(\S+?)@([0-9a-f]{7,64})$/.exec(anchor);
  if (!match?.[1] || !match[2]) return undefined;
  const hash = match[1].indexOf('#');
  const place = hash < 0 ? match[1] : match[1].slice(0, hash);
  const fragment = hash < 0 ? undefined : match[1].slice(hash + 1);
  let decoded = place;
  try {
    decoded = decodeURIComponent(place);
  } catch {
    // A stray `%`: show the anchor as written.
  }
  return { place: decoded, commit: match[2], ...(fragment ? { fragment } : {}) };
}

/** A `code://` anchor for a code location, so the reader can open it. */
export function anchorFor(loc: CodeLoc): string {
  // Whitespace and `%` are percent-encoded, and `#` inside the path (contract 4.3).
  const path = loc.path
    .replace(/%/g, '%25')
    .replace(/\s/g, (c) => encodeURIComponent(c))
    .replace(/#/g, '%23');
  const fragment = loc.symbol
    ? `#${loc.symbol}`
    : loc.lines
      ? `#L${String(loc.lines[0])}${loc.lines[1] !== loc.lines[0] ? `-L${String(loc.lines[1])}` : ''}`
      : '';
  return `code://${loc.repo}/${path}${fragment}@${loc.commit}`;
}

/** A commit id shown short. */
export function shortOid(oid: string): string {
  return oid.slice(0, 10);
}
