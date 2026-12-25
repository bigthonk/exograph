// The rediscovery tests and the example page run over what a real server answered for the
// invented Lantern club (fixture/root), captured by fixture/capture.py. Cases the club does
// not have are built by `lineAt` and `reading`. Neither is part of the bundle.
//
// The story: Alice opens the briefing on 10 December 2026. On that day a year before, the
// club set its loan period and the price of a lost book. The price was replaced in June. A
// volunteer's stipend is from the same day, in a folder she may want left out.

import { ApiError, type ApiClient, type CallOptions } from '../../api/client';
import type {
  Author,
  Graph,
  GraphNote,
  LinksArgs,
  LinksResult,
  ObsLine,
  ReadArgs,
  ReadResult,
  Review,
  Session,
} from '../../api/generated';
import type { Loaded } from '../load';
import type { LineAt } from './candidates';
import lantern from './fixture/lantern.json';

interface Capture {
  session: Session;
  graph: Graph[];
  review: { inference: Review[]; drift: Review[] };
  /** `read` of each whole note, by path. */
  reads: Record<string, ReadResult>;
  /** `read` of one line, and `links` out of it, by path, a line feed and the line id. */
  lines: Record<string, ReadResult>;
  links: Record<string, LinksResult>;
}

/** The captured answers, typed as the contract types them. */
export const LANTERN = lantern as unknown as Capture;
export const VAULT = 'team/lantern';
export const PROJECT = { vault: VAULT, folder: null } as const;
export const ALICE = 'person:alice';
export const TODAY = '2026-12-10';

export const LENDING = 'decisions/lantern-lending.md';
export const ROOMS = 'decisions/lantern-rooms.md';
export const VOLUNTEERS = 'people/volunteers.md';
export const EVENINGS = 'programme/winter-evenings.md';

/** The club's lines, by what each is for. */
export const LINE = {
  /** 21 days: a year old today, and a line of last week links to its note. */
  loans: 'c24872c5a902',
  /** 15 euros: a year old today too, and replaced in June. */
  lostOld: 'e14a613b1bb7',
  /** Said on 29 February 2024. */
  leap: 'c7258749e760',
  /** Applies until 18 December. */
  closing: 'd95cab3972f5',
  /** A fact: nothing makes it matter today. */
  boxes: 'd4fbcebe6640',
  stipend: '824512c925e9',
  evening: '578428997ba4',
} as const;

export interface Call {
  route: string;
  args: unknown;
}

export interface LanternOptions {
  /** Answers instead of the capture, or throws; undefined falls through to it. */
  override?: (call: Call) => unknown;
}

const missing = (what: string) => new ApiError(404, 'not_found', `${what} is not there`);

/**
 * A client that answers as the captured server did and records every call. It serves what
 * the briefing and the card read; anything else, a write above all, fails the test.
 */
export function lanternClient(options: LanternOptions = {}): ApiClient & { calls: Call[] } {
  const calls: Call[] = [];
  const answer = async <T>(route: string, args: unknown, signal: AbortSignal | undefined) => {
    calls.push({ route, args });
    await Promise.resolve();
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    const other = options.override?.({ route, args });
    return (await Promise.resolve(other ?? captured(route, args))) as T;
  };
  const no = (what: string) => () => Promise.reject(new Error(`the card does not ${what}`));
  return {
    calls,
    session: () => Promise.resolve(LANTERN.session),
    openSession: no('open a session'),
    closeSession: no('close a session'),
    post: no('post'),
    call: (tool: string, args: unknown, call?: CallOptions) => answer(tool, args, call?.signal),
    get: (route: string, query?: unknown, call?: CallOptions) =>
      answer(route, query ?? {}, call?.signal),
  } as ApiClient & { calls: Call[] };
}

function captured(route: string, args: unknown): unknown {
  switch (route) {
    case 'graph':
      return LANTERN.graph[0];
    case 'review':
      return LANTERN.review[(args as { kind: 'inference' | 'drift' }).kind][0];
    case 'read': {
      const { note = '', lines } = args as ReadArgs;
      const answer = lines
        ? Object.values(LANTERN.lines).find(
            ({ loc }) => 'note' in loc && loc.note === note && loc.lines?.[0] === lines[0],
          )
        : LANTERN.reads[note];
      if (!answer) throw missing(note);
      return answer;
    }
    case 'links': {
      const { note = '', line_id = '' } = args as LinksArgs;
      const answer = LANTERN.links[`${note}\n${line_id}`];
      if (!answer) throw missing(note);
      return answer;
    }
    default:
      throw new Error(`the card does not call ${route}`);
  }
}

// ---- made-up readings ----

const AUTHOR: Author = {
  id: '00000001',
  kind: 'human',
  actor: ALICE,
  chain: [ALICE],
  owners: {},
  identity_trust: 'local',
  origin: 'record',
};

/** What the page's storage holds, by name. */
export function storedEntries(): Array<[string, string]> {
  const { localStorage } = window;
  return Array.from({ length: localStorage.length }, (_, i) => localStorage.key(i) ?? '').map(
    (key) => [key, localStorage.getItem(key) ?? ''],
  );
}

/** What `read` of one line, and `links` out of it, answer for a line made by `lineAt`. */
export function answersFor(at: LineAt, source: string): (call: Call) => unknown {
  return ({ route, args }) => {
    if (route === 'graph') {
      const graph = structuredClone(LANTERN.graph[0] as Graph);
      const notes = [noteOf(at.note, at.title, 1)];
      graph.vaults[0]?.folders?.push({ path: 'notes', notes });
      return graph;
    }
    if ((args as ReadArgs).note !== at.note) return undefined;
    const { loc } = at.record;
    if (route === 'read') {
      return {
        loc: { ...loc, line_id: undefined },
        text: `${at.raw}\n`,
        truncated: false,
        lines: [at.record],
      };
    }
    const to = { ...loc, note: source, lines: undefined, line_id: undefined };
    const edge = { kind: 'relation', name: 'src', from: loc, to, depth: 1 };
    return route === 'links' ? { edges: [edge], more: false } : undefined;
  };
}

let made = 0;

/**
 * A line that may be offered on `TODAY` but has no reason to be: stated, old, dated, with
 * a source. `raw` is its text as the file has it.
 */
export function lineAt(
  change: Partial<Omit<LineAt, 'record'>> & { record?: Partial<ObsLine> } = {},
): LineAt {
  made += 1;
  const {
    note = 'notes/old.md',
    title = 'Old',
    id = made.toString(16).padStart(12, '0'),
    number = made,
    raw = '- [fact] The lamp is green #stated',
    record = {},
  } = change;
  return {
    note,
    title,
    id,
    number,
    raw,
    record: {
      loc: {
        vault: VAULT,
        note,
        checksum: `sha256:${'0'.repeat(64)}`,
        lines: [number, number],
        line_id: id,
      },
      category: 'fact',
      provenance: 'stated',
      author: AUTHOR,
      written: '2026-05-04',
      date: '2026-05-04',
      valid: { from: '2026-05-04' },
      sources: [{ target: 'Talk 2026-05-04', resolved: true }],
      pointers: [],
      anchors: [],
      ...record,
    },
  };
}

function noteOf(path: string, title: string, lines: number): GraphNote {
  return {
    vault: VAULT,
    path,
    title,
    lines,
    valid_lines: lines,
    cites: true,
    anchored: false,
    prov: { stated: lines, inferred: 0, hunch: 0, none: 0 },
    kinds: { human: lines, ai: 0 },
    categories: ['fact'],
    drifted: 0,
    superseded: 0,
  };
}

/** What `loadProject` would have read, had the vault held these lines and no others. */
export function reading(...lines: readonly LineAt[]): Loaded {
  const paths = [...new Set(lines.map((at) => at.note))].sort();
  const of = (path: string) => lines.filter((at) => at.note === path);
  const titleOf = (path: string) => of(path)[0]?.title ?? '';
  return {
    scope: PROJECT,
    listed: paths.map((path) => noteOf(path, titleOf(path), of(path).length)),
    folders: null,
    notes: paths.map((path) => ({
      vault: VAULT,
      path,
      title: titleOf(path),
      lines: of(path).map((at) => at.record),
      text: new Map(of(path).map((at) => [at.number, at.raw])),
    })),
    review: { inference: [], drift: [] },
    gaps: [],
  };
}
