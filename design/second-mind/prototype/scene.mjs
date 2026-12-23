// @ts-check
// What is drawn, and where. Every note has one place in a fixed plane, worked out from the
// graph alone, so choosing, correcting and coming back never move it. A decision's own
// lines and sources have places around its note, and are drawn once it is chosen.

import { currentOf, idOf, standingOf } from '../lib/decisions.mjs';
import { dayOf } from '../lib/memory.mjs';
import { dateWords, stateOf, whoShort } from './words.mjs';

/**
 * @import { ObsLine } from '../../../ui/src/api/generated.ts'
 * @import { Decision } from '../lib/decisions.mjs'
 * @import { Memory } from '../lib/memory.mjs'
 * @import { Shown } from '../lib/selection.mjs'
 *
 * @typedef {object} Node
 * @property {string} key   The same for a decision's card and its current line: one card.
 * @property {string} item  What choosing it chooses: `decision:<id>`, `line:<id>`, ...
 * @property {string} text
 * @property {string} meta
 * @property {{ state: string, word: string } | null} badge
 * @property {string | null} was
 * @property {boolean} core    Part of the change itself, which a narrow surface shows alone.
 * @property {boolean} chosen
 * @property {boolean} quiet
 * @property {boolean} fresh
 * @property {number} x
 * @property {number} y
 *
 * @typedef {{ from: string, to: string, kind: 'replaced' | 'cites' | 'depends' | 'beside', label: string }} Edge
 * @typedef {{ nodes: Node[], edges: Edge[], focus: string[] }} Scene
 */

/** Between a decision and what stands left and right of it, in the plane's units. */
export const COLUMN = 265;

/**
 * Each note's place. In a folder, a note others depend on stands left of the ones that
 * depend on it; folders follow each other to the right.
 *
 * @param {Memory} memory
 * @returns {Map<string, { x: number, y: number }>}
 */
export function placesOf(memory) {
  const folders = Map.groupBy(memory.notes, (n) => n.path.slice(0, n.path.lastIndexOf('/')));
  const columns = [...folders.entries()]
    .map(([folder, notes]) => ({
      folder,
      hubs: notes.filter((n) => memory.dependents(n.path).length > 0),
      rest: notes.filter((n) => memory.dependents(n.path).length === 0),
    }))
    .sort((a, b) => b.hubs.length - a.hubs.length || (a.folder < b.folder ? -1 : 1))
    .flatMap((f) => [f.hubs, f.rest].filter((column) => column.length > 0));
  const places = new Map();
  columns.forEach((column, i) => {
    column.forEach((note, j) => {
      places.set(note.path, { x: i * COLUMN, y: (j - (column.length - 1) / 2) * 170 });
    });
  });
  return places;
}

/**
 * @param {Memory} memory
 * @param {Shown} shown
 * @param {{ others: boolean, fresh: ReadonlySet<string> }} options `others`: draw the notes
 *   outside the chosen decision too. `fresh`: line ids to mark as just written.
 * @returns {Scene}
 */
export function sceneOf(memory, shown, { others, fresh }) {
  const day = shown.selection.asOf?.slice(0, 10) ?? memory.today;
  const places = placesOf(memory);
  const chosen = shown.decision;
  /** @type {Node[]} */
  const nodes = [];
  /** @type {Edge[]} */
  const edges = [];
  /** @type {string[]} */
  const focus = [];
  const dependents = chosen ? memory.dependents(chosen.note) : [];

  if (chosen) focusOn(chosen);

  for (const note of memory.notes) {
    const at = places.get(note.path) ?? { x: 0, y: 0 };
    const related = dependents.includes(note.path);
    if (note.path === chosen?.note || (!others && !related)) continue;
    const quiet = shown.level !== 'overview' && !related && note.path !== shown.selection.note;
    const own = memory.decisions.filter((d) => d.note === note.path);
    if (own.length === 0) {
      const line = memory.lines.find((l) => l.loc.note === note.path);
      if (line && dayOf(line) > day) continue;
      nodes.push({
        ...plain,
        key: `note:${note.path}`,
        item: `note:${note.path}`,
        text: note.title,
        meta: 'Note',
        quiet: quiet || shown.level === 'overview',
        chosen: note.path === shown.selection.note,
        ...at,
      });
      if (related) focus.push(`note:${note.path}`);
    }
    own.forEach((d, i) => {
      const card = cardOf(d);
      if (!card) return;
      nodes.push({ ...card, quiet, x: at.x, y: at.y + i * 60 });
      if (related) focus.push(card.key);
    });
  }
  // Relations between notes, once both are drawn.
  const drawn = new Map(nodes.map((n) => [noteOfKey(n.key), n.key]));
  for (const { path } of memory.notes) {
    const to = drawn.get(path);
    for (const from of memory.dependents(path)) {
      const key = drawn.get(from);
      if (to && key) edges.push({ from: key, to, kind: 'depends', label: 'depends on' });
    }
  }
  return { nodes, edges, focus };

  /** @param {string} key */
  function noteOfKey(key) {
    if (key.startsWith('note:')) return key.slice(5);
    const id = key.replace(/^main:/, '');
    return memory.decisions.find((d) => d.id === id)?.note ?? key;
  }

  /** A decision as one card. @param {Decision} d @returns {Node | null} */
  function cardOf(d) {
    const [line] = currentOf(d, day, memory.lines).slice(-1);
    if (!line) return null;
    const older = d.lines.filter((l) => standingOf(l, day, memory.lines) === 'replaced');
    const was = older[older.length - 1];
    return {
      ...lineNode(line),
      key: `main:${d.id}`,
      item: `decision:${d.id}`,
      was: was ? memory.words(was) : null,
      chosen: false,
    };
  }

  /** @param {ObsLine} line @returns {Node} */
  function lineNode(line) {
    const id = idOf(line);
    return {
      ...plain,
      key: `line:${id}`,
      item: `line:${id}`,
      text: memory.words(line),
      meta: `${whoShort(line.author)}, ${dateWords(dayOf(line))}`,
      badge: stateOf(line, day, memory),
      chosen: shown.selection.line === id,
      fresh: fresh.has(id),
    };
  }

  /** The decision's own lines and their sources, around its place. @param {Decision} d */
  function focusOn(d) {
    const { x, y } = places.get(d.note) ?? { x: 0, y: 0 };
    const current = currentOf(d, day, memory.lines);
    const older = d.lines.filter((l) => standingOf(l, day, memory.lines) === 'replaced');
    // One place for what was replaced: the line that is open, or else the latest.
    const old = older.find((l) => idOf(l) === shown.selection.line) ?? older[older.length - 1];
    /** @type {Map<ObsLine, Node>} */
    const lines = new Map();
    current.forEach((line, i) => {
      lines.set(line, {
        ...lineNode(line),
        key: i === current.length - 1 ? `main:${d.id}` : `line:${idOf(line)}`,
        x,
        y: y - (current.length - 1 - i) * 130,
      });
    });
    if (old) {
      const more = older.length - 1;
      const node = lineNode(old);
      const meta = more > 0 ? `${node.meta}. ${more} more in the history` : node.meta;
      lines.set(old, { ...node, meta, x: x - COLUMN, y });
    }
    memory
      .beside(d)
      .filter((line) => dayOf(line) <= day)
      .forEach((line, i) => {
        lines.set(line, {
          ...lineNode(line),
          x: x - COLUMN,
          y: y - 150 - i * 130,
        });
      });
    // In a stack: what was replaced, what holds now, then the rest.
    const ordered = [...lines].sort(([a], [b]) => rank(a) - rank(b));
    /** @param {ObsLine} line */
    function rank(line) {
      return line === old ? 0 : current.includes(line) ? 1 : 2;
    }
    for (const [line, node] of ordered) {
      node.core = rank(line) < 2;
      nodes.push(node);
      focus.push(node.key);
      const main = current[current.length - 1];
      const mainNode = main && lines.get(main);
      if (line === old && mainNode) {
        edges.push({ from: node.key, to: mainNode.key, kind: 'replaced', label: 'replaced by' });
      }
      if (rank(line) === 2 && mainNode) {
        edges.push({ from: node.key, to: mainNode.key, kind: 'beside', label: 'same note' });
      }
    }
    for (const [line, node] of ordered) {
      for (const cite of line.sources) {
        const path = memory.sourcePath(memory.vault, cite.target);
        const key = path ? `source:${path}` : `gone:${cite.target}`;
        if (!nodes.some((n) => n.key === key)) {
          nodes.push({
            ...plain,
            key,
            item: key,
            text: cite.target,
            meta: path ? 'Source' : 'Source, not available',
            chosen: path !== undefined && shown.selection.source === path,
            x: node.x,
            y: y + 215,
          });
          focus.push(key);
        }
        // A line beside the decision shows its citation only while it is open.
        if (lines.get(line) === node && (rank(line) < 2 || node.chosen)) {
          edges.push({ from: node.key, to: key, kind: 'cites', label: 'cites' });
        }
      }
    }
  }
}

/** @type {Node} */
const plain = {
  key: '',
  item: '',
  text: '',
  meta: '',
  badge: null,
  was: null,
  core: false,
  chosen: false,
  quiet: false,
  fresh: false,
  x: 0,
  y: 0,
};
