// @ts-check
// One state of the story as the views read it, and a correction made in the browser. It
// holds the server's answers as they came; what it adds is worked out by decisions.mjs.

import { decisionsOf, idOf } from './decisions.mjs';

/**
 * @import { Graph, GraphNote, NoteLoc, ObsLine, LinksResult, ReadResult } from '../../../ui/src/api/generated.ts'
 * @import { Decision } from './decisions.mjs'
 *
 * @typedef {object} Answers
 * @property {Graph} graph
 * @property {Record<string, ReadResult>} reads
 * @property {Record<string, LinksResult>} evidence
 * @property {Record<string, ReadResult>} sources
 *
 * @typedef {object} Correction
 * @property {string} note
 * @property {string} replaces The line id it replaces.
 * @property {string} text
 * @property {string | null} source The title of its source; null when the person states it.
 * @property {string} day
 * @property {string} id       Its line id.
 */

const POINTER = /\s*\[\[[^[\]]+#\^[0-9a-f]{12}\]\]/g;

/**
 * The words of a line, for reading: without its marker, category, tag, stamp, citations,
 * dates and the pointer at the line it replaces, which the page shows in its own way.
 *
 * @param {string} raw
 */
export function wordsOf(raw) {
  return raw
    .replace(/^\s*- \[[^\]]+\] /, '')
    .replace(/@effective(?::\S+|\[[^)]*\)) /, '')
    .replace(/ #(?:stated|inferred|hunch)(?= |$).*$/, '')
    .replace(POINTER, '')
    .trim();
}

/** What the text of a replacement ends with. @param {string} title @param {string} id */
export const pointerTo = (title, id) => ` [[${title}#^${id}]]`;

/**
 * The line `note_append` would write for a correction (contract 4.2), without its marker.
 *
 * @param {Omit<Correction, 'id'>} c
 * @param {string} title  The note's title.
 * @param {string} stamp  `alice@8f5c015b`
 */
export function lineText(c, title, stamp) {
  const evidence =
    c.source === null ? '(unsourced - owner fiat, said in this prototype)' : `src:[[${c.source}]]`;
  const words = c.text.trim();
  return `[supersedes] ${words}${pointerTo(title, c.replaces)} #stated (by:${stamp} ${c.day}) ${evidence} (${c.day})`;
}

/** The date to show for a line. @param {ObsLine} line */
export const dayOf = (line) => line.valid?.from ?? line.date ?? line.written ?? '';

/** Today's date where the reader is. */
export function localDay(now = new Date()) {
  const two = (/** @type {number} */ n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

/** A line's id: the first 12 hex digits of the SHA-256 of its bytes (contract 4.4). @param {string} text */
export async function lineId(text) {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(bytes)]
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
    .slice(0, 12);
}

export class Memory {
  /**
   * @param {Answers} answers
   * @param {readonly Correction[]} corrections Made in this browser, oldest first.
   */
  constructor(answers, corrections = []) {
    this.answers = answers;
    const vault = answers.graph.vaults[0];
    this.vault = vault?.id ?? '';
    this.vaults = answers.graph.vaults.map((v) => v.id);
    /** @type {GraphNote[]} */
    this.notes = (vault?.folders ?? []).flatMap((f) => f.notes);
    this.sources = vault?.sources ?? [];
    /** @type {Map<string, string>} */
    this.raw = new Map();
    /** The words of the lines written here, as they were typed. @type {Map<string, string>} */
    this.typed = new Map();
    /** @type {ObsLine[]} */
    this.lines = [];
    for (const read of Object.values(answers.reads)) {
      const [first] = read.loc && 'lines' in read.loc && read.loc.lines ? read.loc.lines : [1];
      const rows = read.text.split('\n');
      for (const line of read.lines ?? []) {
        this.raw.set(this.key(line), rows[(line.loc.lines?.[0] ?? 1) - first] ?? '');
        this.lines.push(line);
      }
    }
    for (const c of corrections) this.add(c);
    this.decisions = decisionsOf(this.lines);
    /** Today, or the day of the capture for a clock that is behind it. */
    this.today = [localDay(), ...this.lines.map((l) => l.written ?? '')].sort().pop() ?? '';
    this.ticks = [...new Set([...answers.graph.ticks, ...corrections.map((c) => c.day)])].sort();
  }

  /** Withhold a review when its words do not belong to the recorded observation. */
  async verifyReviews() {
    for (const line of this.lines) {
      if (line.category !== 'endorsed') continue;
      const key = this.key(line);
      const raw = this.raw.get(key);
      try {
        if (raw && (await lineId(raw.trim().replace(/^- /, ''))) === idOf(line)) continue;
      } catch {
        // A browser without Web Crypto cannot verify this review.
      }
      this.raw.delete(key);
    }
  }

  /** @param {ObsLine} line */
  key(line) {
    return `${line.loc.note}#${idOf(line)}`;
  }

  /** @param {ObsLine} line */
  words(line) {
    const key = this.key(line);
    return this.typed.get(key) ?? wordsOf(this.raw.get(key) ?? '');
  }

  /** @param {string} path */
  title(path) {
    return (
      this.notes.find((n) => n.path === path)?.title ??
      this.sources.find((s) => s.path === path)?.title ??
      path
    );
  }

  /** @param {string} _vault There is one vault here. @param {string} cited A title or a path. */
  sourcePath(_vault, cited) {
    return this.sources.find((s) => s.title === cited || s.path === cited)?.path;
  }

  /** @param {string | null} vault @param {string} note */
  findNotes(vault, note) {
    return (vault === null || vault === this.vault) && this.notes.some((n) => n.path === note)
      ? [{ vault: this.vault, note }]
      : [];
  }

  /** @param {string} note @param {string} id */
  line(note, id) {
    return this.lines.find((l) => l.loc.note === note && idOf(l) === id);
  }

  /** The decision a line is part of. @param {ObsLine} line */
  decisionOf(line) {
    return this.decisions.find((d) => d.lines.includes(line)) ?? null;
  }

  /** The other lines of a decision's note. @param {Decision} d */
  beside(d) {
    return this.lines.filter((l) => l.loc.note === d.note && !this.decisionOf(l));
  }

  /** What the server had shown the writer before the line. @param {ObsLine} line */
  shownBefore(line) {
    const edges = this.answers.evidence[line.loc.note]?.edges ?? [];
    return edges
      .filter((e) => 'line_id' in e.from && e.from.line_id === idOf(line))
      .flatMap((e) => ('note' in e.to ? [e.to.note] : []));
  }

  /** The notes that say they depend on `note`. @param {string} note */
  dependents(note) {
    return this.answers.graph.edges
      .filter((e) => e.kind === 'relation' && e.name === 'depends_on' && e.to.note === note)
      .map((e) => e.from.note);
  }

  /** The person this is the memory of: the one who writes here. */
  get writer() {
    return this.lines.find((l) => l.author.kind === 'human')?.author;
  }

  /** `alice@8f5c015b`, as in a line's stamp. */
  get stamp() {
    const { actor = '', id = '' } = this.writer ?? {};
    return `${actor.replace(/^person:/, '')}@${id}`;
  }

  /** Adds a correction as the server would return it. @param {Correction} c */
  add(c) {
    const at = this.lines.findIndex((l) => l.loc.note === c.note && idOf(l) === c.replaces);
    const old = this.lines[at];
    const author = this.writer;
    if (!old || !author) return;
    // What was said of the old line's evidence and writing is not true of the new one.
    const { superseded_by: _, write_id: __, unsourced: ___, ...rest } = old;
    /** @type {NoteLoc} */
    const loc = { ...old.loc, line_id: c.id };
    /** @type {ObsLine} */
    const line = {
      ...rest,
      loc,
      category: 'supersedes',
      provenance: 'stated',
      author,
      written: c.day,
      date: c.day,
      valid: { from: c.day },
      sources: c.source === null ? [] : [{ target: c.source, resolved: true }],
      ...(c.source === null ? { unsourced: 'said in this prototype' } : {}),
      pointers: [
        { type: 'supersedes', target: this.title(c.note), line_id: c.replaces, resolved: true },
      ],
      anchors: [],
    };
    this.lines[at] = {
      ...old,
      valid: { from: dayOf(old), to: old.valid?.to ?? c.day },
      superseded_by: [...(old.superseded_by ?? []), loc],
    };
    this.lines.push(line);
    this.typed.set(this.key(line), c.text.trim());
    this.raw.set(this.key(line), `- ${lineText(c, this.title(c.note), this.stamp)}`);
  }
}
