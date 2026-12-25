// The panel's tests and its example page run over what a real server answered for the
// invented Tern ferry (fixture/root), captured by fixture/capture.py. Neither is part of
// the bundle.
//
// The story: on 8 December 2026 Alice wrote down when the last winter sailing leaves, from
// a tide survey. In March 2025 a line of another folder, from the same survey, had ruled
// out waiting at that quay around low water. The crew's night shift rests on it as well.
// Three other notes share only the crew handbook with it, which says nothing. Two questions of
// April have a later line that names them, and one of those lines is disputed.

import { ApiError, type ApiClient, type CallOptions } from '../../api/client';
import type { Graph, ReadResult, Session } from '../../api/generated';
import { loadProject, type Loaded } from '../load';
import tern from './fixture/tern.json';

interface Capture {
  session: Session;
  calls: ReadonlyArray<{ route: string; args: Record<string, unknown>; answer: unknown }>;
}

/** The captured answers, typed as the contract types them. */
export const TERN = tern as unknown as Capture;
export const VAULT = 'team/tern';
export const PROJECT = { vault: VAULT, folder: null } as const;
export const ALICE = 'person:alice';
export const TODAY = '2026-12-10';
/** The day before the sailing was decided. */
export const BEFORE = '2026-12-07';

export const SAILINGS = 'timetable/winter-sailings.md';
export const EAST_QUAY = 'quays/east-quay.md';
export const NIGHT_SHIFT = 'crew/night-shift.md';
export const FOG = 'questions/fog.md';
export const FOG_CALLS = 'safety/fog-calls.md';
export const RAMP_LAMPS = 'quays/ramp-lamps.md';
export const SURVEY = 'sources/tide-survey.md';

/** The lines of the story, by what each is for. */
export const LINE = {
  sailing: '53417304739f',
  lowWater: '228646747bb8',
  nightShift: '48cf6aecaa71',
  whoCancels: 'f9931cc35f96',
  skipper: '1f2875760073',
  howManyLamps: '4042e54bc84b',
  fourLamps: '06086725a2c4',
  tooDark: '668068f80a68',
} as const;

export const WORDS = {
  sailing: 'The last winter sailing leaves the east quay at 18:30',
  lowWater: 'No boat waits at the east quay in the two hours around low water',
  nightShift: 'The night shift of two stays aboard at the evening high water',
  whoCancels: 'Who may cancel a sailing in fog?',
  howManyLamps: 'How many lamps does the ramp need?',
} as const;

export interface Call {
  route: string;
  args: Record<string, unknown>;
}

/** Answers instead of the capture: a value, an `Error` to reject with, or undefined for neither. */
export type Override = (call: Call) => unknown;

const keyOf = (route: string, args: Record<string, unknown>) =>
  JSON.stringify([route, Object.entries(args).sort(([a], [b]) => (a < b ? -1 : 1))]);
const ANSWERS = new Map(TERN.calls.map(({ route, args, answer }) => [keyOf(route, args), answer]));

/** What the captured server answered to a call. */
// eslint-disable-next-line @typescript-eslint/no-unnecessary-type-parameters -- names the answer's type
export function captured<T>(route: string, args: Record<string, unknown>): T {
  const key = keyOf(route, args);
  if (!ANSWERS.has(key)) throw new Error(`no captured answer: ${key}`);
  return structuredClone(ANSWERS.get(key)) as T;
}

/**
 * A client that answers as the captured server did and records every call. It serves the
 * reading routes; a write, or opening a session to write, fails the test.
 */
export function ternClient(override: Override = () => undefined): ApiClient & { calls: Call[] } {
  const calls: Call[] = [];
  const answer = async (
    route: string,
    args: Record<string, unknown>,
    signal: AbortSignal | undefined,
  ) => {
    calls.push({ route, args });
    await Promise.resolve();
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    const other = await Promise.resolve(override({ route, args }));
    if (other instanceof Error) throw other;
    if (route === 'session') return other ?? TERN.session;
    return other ?? captured(route, args);
  };
  const no = (what: string) => () => {
    calls.push({ route: what, args: {} });
    return Promise.reject(new Error(`the panel does not ${what}`));
  };
  return {
    calls,
    session: async (call?: CallOptions) => (await answer('session', {}, call?.signal)) as Session,
    openSession: no('open a session'),
    closeSession: no('close a session'),
    post: no('post'),
    call: (tool: string, args: Record<string, unknown>, call?: CallOptions) =>
      answer(tool, args, call?.signal),
    get: (route: string, query?: Record<string, unknown>, call?: CallOptions) =>
      answer(route, query ?? {}, call?.signal),
  } as unknown as ApiClient & { calls: Call[] };
}

/** Alice as the whole page meets her: with one more vault, which has no note yet. */
export const PAGE_SESSION: Session = {
  ...TERN.session,
  vaults: { read: ['org', VAULT], write: ['org', VAULT] },
};
export const NO_NOTES: Graph = {
  vaults: [{ id: 'org', notes: 0 }],
  edges: [],
  reefs: [],
  ticks: [],
  more: false,
};

/** What the capture lacks and the page around the panel asks for; `more` answers first. */
export const wholePage =
  (more: Override = () => undefined): Override =>
  (call) => {
    const other = more(call);
    if (other !== undefined) return other;
    const { route, args } = call;
    if (route === 'session') return PAGE_SESSION;
    if (route === 'activity') return { more: false, writes: [] };
    // The export reads the text of a note alone.
    if (route === 'read' && args['verbosity'] === undefined)
      return captured('read', { ...args, verbosity: 'detailed' });
    if (route !== 'graph') return undefined;
    const { vault, as_of: day } = args;
    if (vault === undefined)
      return { ...NO_NOTES, vaults: [...NO_NOTES.vaults, { id: VAULT, notes: 9 }] };
    if (vault === 'org') return NO_NOTES;
    // Of the days a comparison asks for, only today and the day before the decision.
    return captured('graph', {
      vault,
      ...(day === undefined ? {} : { as_of: day === TODAY ? TODAY : BEFORE }),
    });
  };

/** The reading of the project the briefing hands to the panel. */
export function ternProject(client: ApiClient = ternClient()): Promise<Loaded> {
  return loadProject(client, PROJECT);
}

/** The session of another person who reads the same vaults. */
export function sessionOf(actor: string): Session {
  return { ...TERN.session, caller: { ...TERN.session.caller, actor } };
}

export const refused = (what = 'That') =>
  new ApiError(404, 'not_found', `${what} is not in a vault you can read.`);

/** Changes one line of one note, in every answer that has it, as an edit on the disk would. */
export function edited(
  note: string,
  line: string,
  change: (read: ReadResult, at: number) => void,
): Override {
  return ({ route, args }) => {
    if (route !== 'read' || args['note'] !== note) return undefined;
    const read = captured<ReadResult>(route, args);
    const at = (read.lines ?? []).findIndex(({ loc }) => loc.line_id === line);
    if (at >= 0) change(read, at);
    return read;
  };
}
