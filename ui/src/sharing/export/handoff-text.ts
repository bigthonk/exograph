// A private draft stays in this tab. Only the chosen words, attribution and
// numbered references below can reach the plain-text clipboard.
import type { GraphNote, ReadResult } from '../../api/generated';
import { excludesCategory, excludesText, type Rules } from '../../briefing/rediscovery/exclusions';
import { complete } from '../../inspector/resume-draft';
import { holdsOn, lineBody, textParts } from '../../provenance/model';
import { buildNote } from '../../provenance/note';
import { locatorText } from '../../provenance/plain';

export interface Claim {
  words: string;
  by: string;
  citations: string[];
  unavailable: boolean;
}

export interface Draft {
  checksum: string;
  day: string;
  claims: Claim[];
}

// Make invisible control characters visible in the copy as well as its preview.
const visible = (text: string) =>
  text.replace(
    /[\p{Cc}\p{Bidi_Control}\u2028\u2029]/gu,
    (char) => '\\u' + char.charCodeAt(0).toString(16).padStart(4, '0'),
  );

/** The same spans that passed the recap exclusions. Never follow a link or read a source body. */
export function draftOf(
  listed: GraphNote,
  day: string,
  spans: ReadResult[],
  rules: Rules,
): Draft | undefined {
  const note = buildNote(spans);
  if (
    !note ||
    note.vault !== listed.vault ||
    note.path !== listed.path ||
    !complete(note, spans) ||
    excludesText(rules, note.title)
  )
    return;
  const rows = note.rows.filter((row) => row.kind === 'observation');
  if (rows.length !== listed.lines) return;
  const claims: Claim[] = [];
  for (const { raw, line } of rows) {
    if (!line.valid || !holdsOn(line, day)) continue;
    if (!raw || excludesCategory(rules, line.category)) return;
    // The body can repeat citations as wiki links or inline anchors, including
    // pointers to other observations. Emit references only from the typed fields.
    const body = textParts(lineBody(raw))
      .map((part) => (part.kind === 'text' ? part.text : '…'))
      .join('')
      .trim();
    // An ambiguous nested or unfinished token cannot be separated safely.
    if (!body || /\[\[|\]\]|code:\/\/|src:\[|\(by:/i.test(body)) return;
    const words = `${line.category} · ${line.provenance ?? 'provenance unknown'} · ${body}`;
    const author = line.author;
    const name = author.chain.length ? author.chain.join(' → ') : author.actor;
    // An unknown kind can still have a name from a legacy stamp.
    const by = name + (author.origin === 'implicit' ? ' (implicit)' : '');
    const citations: string[] = [];
    let unavailable = false;
    for (const ref of line.sources) {
      if (ref.resolved)
        citations.push(`Source · ${ref.target}${ref.at ? ' · ' + locatorText(ref.at) : ''}`);
      else unavailable = true;
    }
    for (const pin of line.anchors) {
      if (pin.drift === 'gone' || pin.drift === 'unresolved') unavailable = true;
      else citations.push(`Code · ${pin.anchor}${pin.drift === 'changed' ? ' (changed)' : ''}`);
    }
    if (excludesText(rules, words, by, ...citations)) return;
    claims.push({
      words: visible(words),
      by: visible(by),
      citations: [...new Set(citations.map(visible))],
      unavailable,
    });
  }
  if (claims.length !== listed.valid_lines || !claims.length) return;
  return { checksum: note.checksum, day, claims };
}

export function supportFor({ citations, unavailable }: Claim, omitted: ReadonlySet<string>) {
  const kept = citations.filter((ref) => !omitted.has(ref));
  const removed = citations.length - kept.length;
  const unsupported = kept.length === 0 && removed > 0;
  const qualification = unsupported
    ? 'Evidence omitted · No citation included'
    : removed > 0
      ? 'Some evidence omitted'
      : '';
  const missing = unavailable ? 'Evidence unavailable' : 'No citation recorded';
  const summary = citations.length
    ? `Citations kept ${kept.length} · removed ${removed}${unavailable ? ' · Some evidence unavailable' : ''}`
    : missing;
  return { kept, unsupported, qualification, summary, missing };
}

export function handoff(
  { day, claims }: Draft,
  omitted: ReadonlySet<string>,
  attribution: boolean,
) {
  const references = new Map<string, number>();
  const unsupported: number[] = [];
  const lines = claims.map((claim, i) => {
    const support = supportFor(claim, omitted);
    const links = support.kept.map((ref) => {
      const number = references.get(ref) ?? references.size + 1;
      references.set(ref, number);
      return `[${number}]`;
    });
    if (support.unsupported) unsupported.push(i + 1);
    return [
      `${i + 1}. ${claim.words}`,
      ...(attribution ? [`By ${claim.by}`] : []),
      ...(support.qualification ? [support.qualification] : []),
      ...(links.length ? [links.join(' ')] : []),
      ...(claim.citations.length ? [] : [support.missing]),
      ...(claim.unavailable && claim.citations.length ? ['Some evidence unavailable'] : []),
    ].join(' · ');
  });
  const evidence = [...references].map(([ref, number]) => `[${number}] ${ref}`);
  const text = lines.length
    ? [
        `Project handoff · selected observations as of ${day}`,
        'A copy grants no access. References may be unavailable.',
        '',
        ...lines,
        ...(evidence.length ? ['', ...evidence] : []),
      ].join('\n')
    : '';
  return {
    text,
    bytes: new TextEncoder().encode(text).length,
    sources: [...references.keys()].filter((ref) => ref.startsWith('Source ·')).length,
    count: references.size,
    unsupported,
  };
}
