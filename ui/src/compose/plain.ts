// Quick capture in ordinary words: a person's text as the one line a note holds, a
// line's text without the tokens and pointers they need not know, and a vault, a topic
// and a mistake said plainly. Pure, no React. The rules a draft must meet stay in
// draft.ts; this only words them.

import { parseLine, pointerText } from '../provenance';
import type { Draft, DraftProblem, Target } from './draft';

/** The kinds quick capture offers, as categories; the composer takes any. */
export const KINDS = [
  ['decision', 'Decision'],
  ['fact', 'Fact'],
  ['rule', 'Rule'],
  ['question', 'Open question'],
] as const;

/** What a category is called; one quick capture does not offer keeps its own name. */
export function kindName(category: string): string {
  if (category === 'supersedes' || category === 'superseded') return 'Correction';
  return KINDS.find(([kind]) => kind === category)?.[1] ?? category;
}

/** Text as one line: every run of whitespace a space, zero-width characters dropped. */
export function oneLine(text: string): string {
  return text
    .replace(/[\u200b\u2060\ufeff]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

/** The pointer a correction ends with, in the forms the page and the server write it. */
const REPLACING = /,?\s*\b(?:replacing|replaces)\s+\[\[[^[\]]*#\^[0-9a-f]{12}\]\]\.?$/i;

/** What a raw line says: its words, and for a replacement no pointer at what it replaced. */
export function plainText(raw: string): string {
  const { body, category } = parseLine(raw);
  if (category !== 'supersedes' && category !== 'superseded') return body;
  const words = body.replace(REPLACING, '').trim();
  // A line that is only a pointer keeps it: there is nothing else to show.
  return words === '' ? body : words;
}

/** The text a draft sends for the person's words: with the pointer, for a correction. */
export function draftText(words: string, target: Target | undefined): string {
  const line = oneLine(words);
  if (!target || line === '') return line;
  const pointer = pointerText(target.title, target.lineId);
  return /[.!?…]$/.test(line) ? `${line} Replaces ${pointer}` : `${line}, replacing ${pointer}`;
}

/** Who can read a vault, from its id (contract 7.3): what "where" means to a person. */
export function scopeOf(vault: string): string {
  const [kind, name] = [vault.split('/')[0], vault.split('/').slice(1).join('/')];
  if (vault === 'org') return 'Shared with the whole organisation';
  if (kind === 'team' && name) return `Shared with team ${name}`;
  if (kind === 'person' && name) return `Private to ${name} and assistants acting for them`;
  return vault;
}

/** Where in a source: `m4` is message 4, `p.41` page 41; a date is itself. */
export function placeText(at: string): string {
  return at.replace(/^m(?=\d)/, 'message ').replace(/^p\.(?=\d)/, 'page ');
}

/**
 * The path a new topic's note gets; undefined when the topic has no letter or digit. The
 * `nth` is for a path another topic took: `C++` and `C` make the same first one.
 */
export function topicPath(topic: string, nth = 1): string | undefined {
  if (topic.endsWith('.md')) return topic;
  const slug = Array.from(
    topic
      .normalize('NFKC')
      .toLowerCase()
      .replace(/[^\p{L}\p{N}\p{M}]+/gu, '-')
      .replace(/^-/, ''),
  )
    .slice(0, 80)
    .join('')
    .replace(/-$/, '');
  return slug === '' ? undefined : `notes/${slug}${nth > 1 ? `-${String(nth)}` : ''}.md`;
}

/** The title a new topic's note gets: the topic, or the file name of a typed path. */
export function topicTitle(topic: string): string {
  return topic.endsWith('.md') ? (topic.split('/').pop() ?? topic).slice(0, -3) : topic;
}

/** Why a topic cannot name a note; undefined when it can. */
export function topicProblem(topic: string): string | undefined {
  if (topic === '') return 'Give it a topic, such as Launch date.';
  // A later correction points at the note by its title, `[[title#^id]]`.
  if (/[[\]|#]/.test(topic)) return 'Leave [ ] | and # out of the topic.';
  return topicPath(topic) === undefined ? 'A topic needs a letter or a digit.' : undefined;
}

/** What stands behind the draft, and how sure a reader can be of it. */
export function basisOf(draft: Draft, sources: readonly { title: string }[], anchors: number) {
  const cited = sources.map((s) => s.title.trim()).join('; ');
  if (cited) return `Stated by you, citing ${cited}`;
  if (draft.evidence === 'unsourced') {
    const where = draft.unsourced.trim();
    return `Stated by you, with no source to check${where ? `: ${where}` : ''}`;
  }
  return anchors > 0
    ? 'Stated by you, pointing at the code in the text'
    : 'Not chosen yet: say how you know it';
}

const TOKENS: ReadonlyArray<readonly [RegExp, string]> = [
  [
    /closing \(date\)/,
    'Take the date at the end out of its brackets, as in “on 2026-12-18”: Exograph adds a date there itself.',
  ],
  [/@effective/, 'Take out “@effective”: Exograph uses it as a mark of its own.'],
  [/src: citation/, 'Take out “src:[[…]]” and choose the source below instead.'],
  [/unsourced marker/, 'Take out “(unsourced …)” and say where it was said below instead.'],
  [/\(by:…\) stamp/, 'Take out “(by:…)”: Exograph adds your name itself.'],
  [/provenance tag/, 'Take out #stated, #inferred or #hunch: Exograph adds the mark itself.'],
];

/** A draft's problem in the words of quick capture, which shows fewer fields. */
export function plainProblem(problem: DraftProblem, draft: Draft): string {
  const { field, message } = problem;
  if (field === 'text') {
    if (message.startsWith('Write what')) {
      return draft.kind === 'new'
        ? 'Write what should be remembered.'
        : 'Write what it should say instead.';
    }
    return TOKENS.find(([token]) => token.test(message))?.[1] ?? message;
  }
  if (field === 'evidence') {
    return draft.evidence === 'unsourced'
      ? 'Say where or when this was said.'
      : draft.evidence === 'anchors'
        ? 'Link the code in the text, or choose another way you know it.'
        : 'Choose a source, or say you are stating it yourself.';
  }
  return message;
}
