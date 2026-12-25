// Made-up lines for the rules' tests, as `read` gives them. The dates, the pointers and
// `superseded_by` follow from the text, as they do on the server. Tests only.

import type { Author, NoteLoc, ObsLine, ReadResult } from '../../api/generated';
import { isPerson, parseLine } from '../../provenance';

export const VAULT = 'team/yard';
export const TODAY = '2026-10-20';

export interface Made {
  /** 12 hex digits. */
  id: string;
  text: string;
  /** `person:ada` unless given; one that is no person is an AI acting for ada. */
  by?: string;
  /** Overrides of the record, applied last. */
  record?: Partial<ObsLine>;
}

function authorOf(actor: string): Author {
  const human = isPerson(actor);
  return {
    id: '00000000',
    kind: human ? 'human' : 'ai',
    actor,
    chain: human ? [actor] : ['person:ada', actor],
    owners: human ? {} : { [actor]: 'person:ada' },
    identity_trust: 'local',
    origin: 'record',
  };
}

export function noteLoc(note: string, id: string, line: number): NoteLoc {
  const checksum = `sha256:${'a'.repeat(64)}`;
  return { vault: VAULT, note, checksum, lines: [line, line], line_id: id };
}

/** Title lines before the first line of a made note. */
const HEAD = 2;

/** One `read` answer for each of `notes`, whose lines may point at each other. */
export function made(notes: Record<string, readonly Made[]>): ReadResult[] {
  const all = Object.entries(notes).flatMap(([note, lines]) =>
    lines.map((line, i) => ({ ...line, note, loc: noteLoc(note, line.id, i + 1 + HEAD) })),
  );
  const pointers = (text: string) => [...text.matchAll(/\[\[([^\]#]+)#\^([0-9a-f]{12})\]\]/g)];
  return Object.entries(notes).map(([note, lines]) => ({
    loc: { vault: VAULT, note, checksum: `sha256:${'a'.repeat(64)}` },
    text: `# ${titleOf(note)}\n\n${lines.map((l) => `- ${l.text}`).join('\n')}\n`,
    truncated: false,
    lines: lines.map((line, i): ObsLine => {
      const raw = `- ${line.text}`;
      const parsed = parseLine(raw);
      const by = all.filter(
        (o) =>
          o.text.startsWith('[supersedes]') && pointers(o.text).some(([, , id]) => id === line.id),
      );
      const from = parsed.effective?.from ?? parsed.date;
      const starts = by.flatMap((o) => {
        const p = parseLine(`- ${o.text}`);
        return p.effective?.from ?? p.date ?? [];
      });
      const to = parsed.effective?.to ?? starts.sort()[0];
      const type = { supersedes: 'supersedes', contradiction: 'contradicts' } as const;
      const kind = type[parsed.category as keyof typeof type] as
        (typeof type)[keyof typeof type] | undefined;
      return {
        loc: noteLoc(note, line.id, i + 1 + HEAD),
        category: parsed.category ?? '',
        provenance: parsed.provenance ?? null,
        author: authorOf(line.by ?? 'person:ada'),
        ...(parsed.stamp ? { written: parsed.stamp.date } : {}),
        ...(parsed.date ? { date: parsed.date } : {}),
        ...(from ? { valid: { from, ...(to ? { to } : {}) } } : {}),
        sources: parsed.sources.map((s) => ({ ...s, resolved: true })),
        ...(parsed.unsourced === undefined ? {} : { unsourced: parsed.unsourced }),
        pointers: kind
          ? pointers(line.text).map(([, target = '', id = '']) => ({
              type: kind,
              target,
              line_id: id,
              resolved: true,
            }))
          : [],
        anchors: [],
        ...(by.length > 0 ? { superseded_by: by.map((o) => o.loc) } : {}),
        ...line.record,
      };
    }),
  }));
}

export function titleOf(note: string): string {
  return note.replace(/\.md$/, '');
}

/** A line's text with its usual tokens: stated, stamped and observed on `day`, and cited. */
export function text(body: string, day: string, tag = '#stated', written = day): string {
  return `${body} ${tag} (by:ada ${written}) src:[[Log]] @m1 (${day})`;
}
