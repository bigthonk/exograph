import type { NoteLoc, ObsLine, ReadResult } from '../api/generated';
import { holdsOn, lineBody, replacedCount, type NoteView } from '../provenance';

export function bytes(text: string): number {
  return new TextEncoder().encode(text).length;
}

// Quote note content as inert inline code, including any Markdown or backticks.
function quote(text: string): string {
  let fence = '`';
  for (const run of text.matchAll(/`+/g)) {
    if (run[0].length >= fence.length) fence = run[0] + '`';
  }
  return `${fence} ${text.replace(/[\r\n]/g, ' ')} ${fence}`;
}

function belongs(loc: NoteLoc, note: NoteView): boolean {
  return (
    !loc.cut && loc.vault === note.vault && loc.note === note.path && loc.checksum === note.checksum
  );
}

// buildNote joins spans for display. Never export a mixture of projects or revisions,
// or assume that a partial read included all the corrections and objections.
export function complete(note: NoteView, reads: readonly ReadResult[]): boolean {
  return (
    reads.at(-1)?.truncated === false &&
    reads.every(
      (read) =>
        !read.cut &&
        'note' in read.loc &&
        belongs(read.loc, note) &&
        (read.lines ?? []).every(
          (line) =>
            !line.cut &&
            belongs(line.loc, note) &&
            !line.author.cut &&
            !line.valid?.cut &&
            !line.sources.some((s) => s.cut) &&
            !line.anchors.some((a) => a.cut) &&
            !line.pointers.some((p) => p.cut) &&
            !line.superseded_by?.some((loc) => loc.cut),
        ),
    )
  );
}

// Only explicit categories supply actions. A correction might change a decision,
// a question or something else, so preserve its own label.
const priorities = [
  'Next action',
  'Decision',
  'Correction',
  'Open question',
  'Disputed',
  'Needs review',
  'Affected file',
  'Rejected',
  'Unconfirmed',
];

function label(line: ObsLine, disputed: Set<string>): string | undefined {
  if (line.category === 'contradiction' || disputed.has(line.loc.line_id ?? '')) return 'Disputed';
  if (!line.valid || !line.provenance || line.pointers.some((p) => !p.resolved))
    return 'Needs review';
  if (line.provenance !== 'stated') return 'Unconfirmed';
  switch (line.category) {
    case 'decision':
      return 'Decision';
    case 'supersedes':
      return line.pointers.length ? 'Correction' : 'Needs review';
    case 'question':
      return 'Open question';
    case 'next':
    case 'todo':
    case 'follow-up':
      return 'Next action';
    case 'rejected':
      return 'Rejected';
    default:
      return line.anchors.length ? 'Affected file' : undefined;
  }
}

function item(kind: string, body: string, line: ObsLine, number: number, id: string): string {
  const { author, provenance, sources, anchors } = line;
  const by = author.chain.length > 1 ? author.chain.join(' → ') : author.actor;
  const cite = [
    quote(`L${number} #^${id}`),
    `${author.kind} ${quote(by)}${author.origin === 'implicit' ? ' (implicit)' : ''}`,
    line.valid?.from ?? 'undated',
  ];
  for (const src of sources) {
    cite.push(
      src.resolved
        ? `source ${quote([src.target, src.at].filter(Boolean).join(' '))}`
        : 'source unavailable',
    );
  }
  for (const pin of anchors) cite.push(`code ${quote(pin.anchor)} (${pin.drift})`);
  if (!sources.length && !anchors.length) cite.push(line.unsourced ? 'owner fiat' : 'no source');
  return `- **${kind}** (${provenance ?? 'no provenance'}) ${quote(body)}  \n  ${cite.join(' · ')}\n`;
}

/** Only observations of this note. No source bodies, session evidence or linked notes. */
export function handoff(note: NoteView, day: string, filter: string, budget: number) {
  const observations = note.rows.filter((row) => row.kind === 'observation');
  const starts = new Map(observations.map(({ line }) => [line.loc.line_id, line.valid?.from]));
  const startOf = (loc: NoteLoc) => (belongs(loc, note) ? starts.get(loc.line_id) : undefined);
  const current = observations.filter(
    ({ line, raw }) => holdsOn(line, day) && !replacedCount(line, day, { raw, startOf }),
  );
  // A filter or a small budget must never hide an objection and promote its target.
  const disputed = new Set<string>();
  for (const { line } of current) {
    for (const p of line.pointers) {
      if (p.type === 'contradicts') disputed.add(p.line_id);
    }
  }

  const match = filter.trim().toLowerCase();
  const items = [];
  let filtered = 0;
  let unresolved = 0;
  for (const { line, raw, number } of current) {
    if (!raw || !line.loc.line_id) continue;
    const body = lineBody(raw);
    if (!body.toLowerCase().includes(match)) {
      filtered++;
      continue;
    }
    const kind = label(line, disputed);
    if (!kind || !body) continue;
    if (['Open question', 'Disputed', 'Needs review', 'Unconfirmed'].includes(kind)) unresolved++;
    items.push({
      rank: priorities.indexOf(kind),
      text: item(kind, body, line, number, line.loc.line_id),
    });
  }
  items.sort((a, b) => a.rank - b.rank);

  const heading = `# Resume ${quote(`${note.vault ?? ''}/${note.path}`)} · ${day}\n${quote(note.checksum)}\n\n`;
  const other = current.length - filtered - items.length;
  const summary = (included: number) =>
    `\nUnresolved: ${unresolved}. Omitted at generation: ${observations.length - current.length} replaced or outside date, ${filtered} filtered, ${other} other or incomplete, ${items.length - included} over budget.`;
  let size = bytes(heading);
  const included: string[] = [];
  for (const { text } of items) {
    const cost = bytes(text);
    if (size + cost + bytes(summary(included.length + 1)) > budget) continue;
    included.push(text);
    size += cost;
  }
  const report = summary(included.length);
  return { markdown: included.length ? heading + included.join('') + report : '', report };
}
