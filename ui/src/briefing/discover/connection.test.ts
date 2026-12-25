import { beforeEach, describe, expect, it } from 'vitest';

import type { Graph, LinksResult, NoteLoc, ObsLine, ReadResult } from '../../api/generated';
import { planRoute } from '../../atlas/discovery';
import type { Loaded } from '../load';
import { rulesOf, type Exclusions } from '../rediscovery/exclusions';
import { findConnection, type Ask } from './connection';
import {
  BEFORE,
  EAST_QUAY,
  FOG_CALLS,
  LINE,
  NIGHT_SHIFT,
  SAILINGS,
  SURVEY,
  TODAY,
  VAULT,
  WORDS,
  captured,
  edited,
  refused,
  ternClient,
  ternProject,
  type Override,
} from './testing';

let project: Loaded;
beforeEach(async () => {
  project = await ternProject();
});

/** The checksum a note has in the capture. */
const checksumOf = (note: string) => {
  const args = { vault: VAULT, note, direction: 'both', kind: ['relation'], limit: 100 };
  const { edges = [] } = captured<LinksResult>('links', { ...args, verbosity: 'concise' });
  const ends = edges.flatMap(({ from, to }) => [from, to]);
  return ends.find((end): end is NoteLoc => 'note' in end && end.note === note)?.checksum ?? '';
};

const ask = (change: Partial<Ask> & { exclusions?: Exclusions; topics?: string[] } = {}): Ask => {
  const { exclusions = {}, topics = [], ...rest } = change;
  return {
    day: TODAY,
    leftOut: { rules: rulesOf(exclusions), topics },
    offers: () => true,
    ...rest,
  };
};
/** Reads the project again as the overridden server gives it, and looks for a connection. */
async function found(override?: Override, change?: Parameters<typeof ask>[0]) {
  const client = ternClient(override);
  return findConnection(client, await ternProject(client), ask(change));
}
/** The line's text in every answer, and with it its record, changed. */
const rewrite = (note: string, line: string, change: (record: ObsLine) => void) =>
  edited(note, line, (read, at) => {
    const record = read.lines?.[at];
    if (record) change(record);
  });

describe('the connection of the day', () => {
  it('pairs a line of this week with an older one of another folder that cites the same source', async () => {
    const api = ternClient();
    const connection = await findConnection(api, project, ask());
    expect(connection).toMatchObject({
      current: { note: SAILINGS, line: LINE.sailing, words: WORDS.sailing, written: '2026-12-08' },
      older: { note: EAST_QUAY, line: LINE.lowWater, words: WORDS.lowWater, written: '2025-03-04' },
      via: { note: SURVEY, title: 'Tide survey', cited: true },
      daysApart: 644,
    });
    expect(connection?.reason).toBe(
      'The passage in “Winter sailings” was recorded on 2026-12-08, 644 days after the one in “East quay” in another folder or vault. Both notes cite sources/tide-survey.md.',
    );
    expect(connection?.uncertainty).toContain('uncertain');
    expect(new Set(api.calls.map(({ route }) => route))).toEqual(
      new Set(['graph', 'links', 'read']),
    );
  });

  it('gives the journey a line behind every step', async () => {
    const connection = await findConnection(ternClient(), project, ask());
    if (!connection) throw new Error('no connection');
    const { suggestion, checksums } = connection;
    expect(suggestion.edges?.map((edge) => [edge.kind, edge.evidence[0]?.loc])).toMatchObject([
      ['citation', { note: SAILINGS, line_id: LINE.sailing }],
      ['citation', { note: EAST_QUAY, line_id: LINE.lowWater }],
    ]);
    const route = planRoute(suggestion, { vaults: new Set([VAULT]), checksums });
    expect(route?.legs.map((leg) => leg.status)).toEqual(['established', 'established']);
  });

  it('does not take a source that many notes cite for a connection', async () => {
    // Without the tide survey the sailing's note shares only the crew handbook with others.
    expect(await found(undefined, { exclusions: { notes: [SURVEY] } })).toBeUndefined();
  });

  it('is about the line that cites, and no other line of its note', async () => {
    // What is left of the note this week is the size of the boat, from the handbook.
    expect(await found(undefined, { exclusions: { words: ['18:30'] } })).toBeUndefined();
  });

  it('asks the server for nothing when the reading has no recent or no old line', async () => {
    const api = ternClient();
    const quiet = { ...project, notes: project.notes.filter(({ path }) => path !== SAILINGS) };
    quiet.notes = quiet.notes.filter(({ path }) => path !== 'quays/ramp-lamps.md');
    expect(await findConnection(api, quiet, ask())).toBeUndefined();
    const fresh = { ...project, notes: project.notes.filter(({ path }) => path === SAILINGS) };
    expect(await findConnection(api, fresh, ask())).toBeUndefined();
    expect(api.calls).toEqual([]);
  });

  it('offers the next line when the best is not to be offered', async () => {
    const next = await found(undefined, { offers: ({ line }) => line !== LINE.lowWater });
    expect(next?.older).toMatchObject({ note: NIGHT_SHIFT, line: LINE.nightShift });
    expect(await found(undefined, { offers: () => false })).toBeUndefined();
  });
});

describe('what a person left out', () => {
  it.each<[string, Exclusions]>([
    ['its note', { notes: [EAST_QUAY] }],
    ['its folder', { folders: ['quays'] }],
    ['a word in it', { words: ['low water'] }],
    ['the path of its source, which it cites by title', { notes: [SURVEY] }],
    ['the folder of its source', { folders: ['sources'] }],
    ['a word of its title', { words: ['east quay', 'sailing leaves nowhere'] }],
  ])('is not offered by %s', async (_, exclusions) => {
    const connection = await found(undefined, { exclusions });
    expect(connection?.older.note).not.toBe(EAST_QUAY);
  });

  it('is not offered by a topic excluded in Themes and gaps', async () => {
    const connection = await found(undefined, { topics: ['low water'] });
    expect(connection?.older.note).toBe(NIGHT_SHIFT);
  });

  it('is not offered when it also cites an excluded source, by its title', async () => {
    const two = rewrite(EAST_QUAY, LINE.lowWater, (record) => {
      record.sources.push({ target: 'Crew handbook', resolved: true });
    });
    const exclusions = { notes: ['sources/crew-handbook.md'] };
    expect((await found(two))?.older.note).toBe(EAST_QUAY);
    expect((await found(two, { exclusions }))?.older.note).toBe(NIGHT_SHIFT);
  });

  it('starts nothing, joins nothing and is not on the map', async () => {
    expect(await found(undefined, { exclusions: { notes: [SAILINGS] } })).toBeUndefined();
    expect(await found(undefined, { exclusions: { words: ['tide survey'] } })).toBeUndefined();
    const connection = await found(undefined, { exclusions: { folders: ['crew'] } });
    expect(connection?.older.note).toBe(EAST_QUAY);
    expect(JSON.stringify(connection?.vault)).not.toContain('crew/');
    expect(connection?.vault.folders.map(({ path }) => path)).not.toContain('crew');
  });
});

describe('a line that does not stand', () => {
  it('is not offered when it was replaced', async () => {
    const by = rewrite(EAST_QUAY, LINE.lowWater, (record) => {
      record.superseded_by = [{ ...record.loc, line_id: 'aaaaaaaaaaaa' }];
    });
    expect((await found(by))?.older.note).toBe(NIGHT_SHIFT);
  });

  it('is not offered when a contradiction disputes it, wherever that is', async () => {
    const disputes = rewrite('quays/ramp-lamps.md', LINE.tooDark, (record) => {
      record.pointers = [
        { type: 'contradicts', target: 'East quay', line_id: LINE.lowWater, resolved: true },
      ];
    });
    expect((await found(disputes))?.older.note).toBe(NIGHT_SHIFT);
  });

  it('is not offered when it is only inferred', async () => {
    const guessed = rewrite(EAST_QUAY, LINE.lowWater, (record) => {
      record.provenance = 'hunch';
    });
    expect((await found(guessed))?.older.note).toBe(NIGHT_SHIFT);
  });

  it('is not offered when it says what the recent one says', async () => {
    const repeat = edited(EAST_QUAY, LINE.lowWater, (read) => {
      read.text = read.text.replace(WORDS.lowWater, WORDS.sailing);
    });
    expect((await found(repeat))?.older.note).toBe(NIGHT_SHIFT);
  });
});

describe('the lines behind a route', () => {
  /** East quay with one more old line, in the text and among the links to what it cites. */
  const more =
    (written: string, name: string | undefined, start?: string): Override =>
    ({ route, args }) => {
      const id = 'bbbbbbbbbbbb';
      if (route === 'read' && args['note'] === EAST_QUAY) {
        const one = args['lines'] !== undefined;
        const read = captured<ReadResult>('read', {
          vault: VAULT,
          note: EAST_QUAY,
          verbosity: 'detailed',
        });
        const [record] = structuredClone(read.lines ?? []);
        if (!record) throw new Error('no line');
        record.loc = { ...record.loc, line_id: id, lines: [15, 15] };
        record.date = record.written = written;
        record.valid = { from: written };
        const added = '- [decision] The bench at the quay was moved #stated';
        const text = read.text.trimEnd().split('\n').slice(0, 14).concat(added);
        if (!one) return { ...read, text: text.join('\n'), lines: [...(read.lines ?? []), record] };
        return (args['lines'] as number[])[0] === 15
          ? { ...read, loc: { ...read.loc, lines: [15, 15] }, text: added, lines: [record] }
          : undefined;
      }
      if (route !== 'links' || args['note'] !== SURVEY || !name) return undefined;
      const links = captured<LinksResult>('links', args);
      const edge = links.edges?.find(({ from }) => 'note' in from && from.note === EAST_QUAY);
      if (edge && start !== 'none') {
        links.edges?.unshift({ ...edge, name, from: { ...edge.from, line_id: id } });
      }
      return links;
    };

  /** The same answers with the sailings' note in the folder of the quays. */
  const MOVED = 'quays/winter-sailings.md';
  const swap = (value: unknown, from: string, to: string): Record<string, unknown> =>
    JSON.parse(JSON.stringify(value).replaceAll(from, to)) as Record<string, unknown>;
  const sameFolder =
    (override: Override): Override =>
    ({ route, args }) => {
      if (route === 'session') return undefined;
      const call = { route, args: swap(args, MOVED, SAILINGS) };
      return swap(override(call) ?? captured(route, call.args), SAILINGS, MOVED);
    };

  it('are those that cite the source, and none that only names it', async () => {
    const connection = await found(more('2024-06-01', 'mentions'));
    expect(connection?.older.line).toBe(LINE.lowWater);
  });

  it('are found behind a newer line of the note that has nothing to do with it', async () => {
    const connection = await found(more('2026-10-26', undefined));
    expect(connection?.older.line).toBe(LINE.lowWater);
  });

  it('are found in the same folder, where a pair has to be 90 days apart', async () => {
    // The newer of two lines on the same source is too near; the older one is not.
    const near = await found(sameFolder(more('2026-10-26', 'src')));
    expect(near).toMatchObject({
      current: { note: MOVED },
      older: { note: EAST_QUAY, line: LINE.lowWater },
      daysApart: 644,
    });
  });
});

describe('the look before it is shown', () => {
  /** An answer to the reading of one line only, which is what the last look asks. */
  const atTheEnd =
    (note: string, answer: () => unknown): Override =>
    ({ route, args }) =>
      route === 'read' && args['note'] === note && args['lines'] ? answer() : undefined;

  it('stays silent when an end may not be read any more', async () => {
    for (const note of [SAILINGS, EAST_QUAY]) {
      await expect(found(atTheEnd(note, () => refused()))).rejects.toThrow('not in a vault');
    }
  });

  it('goes on to another when the line was edited, replaced or cut since', async () => {
    const line = { vault: VAULT, note: EAST_QUAY, lines: [13, 13], verbosity: 'detailed' };
    const change = (edit: (read: ReadResult) => void) =>
      atTheEnd(EAST_QUAY, () => {
        const read = captured<ReadResult>('read', line);
        edit(read);
        return read;
      });
    const record = (edit: (line: ObsLine) => void) => (read: ReadResult) => {
      for (const line of read.lines ?? []) edit(line);
    };
    const changes: Array<(read: ReadResult) => void> = [
      (read) => {
        read.lines = [];
      },
      (read) => {
        read.cut = true;
      },
      (read) => {
        read.truncated = true;
      },
      record((line) => {
        line.superseded_by = [line.loc];
      }),
      record((line) => {
        line.cut = true;
      }),
    ];
    for (const edit of changes) {
      expect((await found(change(edit)))?.older.note).toBe(NIGHT_SHIFT);
    }
  });

  /** Two links between the same ends, as one list or in every one that has them. */
  const linksWith = (
    note: string,
    direction: string,
    change: (links: Required<LinksResult>['edges']) => void,
  ): Override =>
    function answer({ route, args }) {
      if (route !== 'links' || args['note'] !== note || args['direction'] !== direction) return;
      const links = captured<LinksResult>('links', args);
      change((links.edges ??= []));
      return links;
    };

  it.each(['from', 'to'] as const)('takes no link whose %s end was cut', async (end) => {
    const cut = linksWith(SURVEY, 'in', (edges) => {
      for (const edge of edges) if ('note' in edge[end]) edge[end].cut = true;
    });
    expect(await found(cut)).toBeUndefined();
  });

  it('does not take a note of another vault for one of the same path', async () => {
    const elsewhere = linksWith(SURVEY, 'in', (edges) => {
      for (const { from } of edges) {
        if ('note' in from && from.note === EAST_QUAY) from.vault = 'org';
      }
    });
    expect((await found(elsewhere))?.older.note).toBe(NIGHT_SHIFT);
    // Nor is a line here disputed by what is said of its copy there.
    const there = linksWith(SAILINGS, 'both', (edges) => {
      const [edge] = edges;
      if (!edge || !('note' in edge.from)) throw new Error('no link');
      const from = { ...edge.from, line_id: 'cccccccccccc' };
      const to = { ...edge.from, vault: 'org', note: EAST_QUAY, line_id: LINE.lowWater };
      edges.push({ ...edge, name: 'contradicts', from, to });
    });
    expect((await found(there))?.older.note).toBe(EAST_QUAY);
  });

  it('sees a direct link, and a route that is gone, since the first look', async () => {
    const direct = linksWith(EAST_QUAY, 'both', (edges) => {
      const [edge] = edges;
      if (!edge || !('note' in edge.from)) throw new Error('no link');
      edges.push({ ...edge, name: 'endorses', to: { ...edge.from, note: SAILINGS } });
    });
    // The citation is written three times: that is one route, and one of the three looks.
    const thrice = linksWith(SURVEY, 'in', (edges) => {
      edges.push(...structuredClone(edges), ...structuredClone(edges));
    });
    const own = linksWith(SAILINGS, 'both', (edges) => {
      edges.push(...structuredClone(edges), ...structuredClone(edges));
    });
    let looks = 0;
    const all: Override = (call) => {
      if (call.route === 'read' && call.args['note'] === EAST_QUAY && call.args['lines'])
        looks += 1;
      return [direct, thrice, own].map((one) => one(call)).find((answer) => answer !== undefined);
    };
    expect((await found(all))?.older.note).toBe(NIGHT_SHIFT);
    // As the older line, and as the one that carries the link.
    expect(looks).toBe(2);
    const gone: Override = ({ route, args }) => {
      if (route !== 'links' || args['direction'] !== 'both') return undefined;
      const links = captured<LinksResult>('links', args);
      links.edges = (links.edges ?? []).filter(
        ({ from }) => !('note' in from && from.note === EAST_QUAY),
      );
      return links;
    };
    expect((await found(gone))?.older.note).toBe(NIGHT_SHIFT);
  });

  it('takes a link from the list of the note that has it, at the version that was read', async () => {
    // The source's list is from before the edit that took the citation out.
    const older = linksWith(EAST_QUAY, 'both', (edges) => {
      edges.length = 0;
    });
    expect((await found(older))?.older.note).toBe(NIGHT_SHIFT);
    const edited = linksWith(EAST_QUAY, 'both', (edges) => {
      for (const { from } of edges) if ('note' in from) from.checksum = 'sha256:1';
    });
    expect((await found(edited))?.older.note).toBe(NIGHT_SHIFT);
  });

  it('gives the next older line its turn when three routes lead to one that is gone', async () => {
    const [handbook, meeting] = ['sources/crew-handbook.md', 'sources/skippers-meeting.md'];
    const to = (note: string) => ({ vault: VAULT, note, checksum: checksumOf(note) });
    const cites = (note: string, line_id: string, source: string) => ({
      kind: 'relation',
      name: 'src',
      depth: 1,
      from: { ...to(note), line_id },
      to: to(source),
    });
    const three: Override = ({ route, args }) => {
      if (route === 'graph' && args['as_of'] !== undefined) {
        return { ...captured<Graph>('graph', args), edges: [] };
      }
      if (route === 'read' && args['note'] === EAST_QUAY && args['lines']) {
        return { ...captured<ReadResult>('read', args), lines: [] };
      }
      if (route !== 'links') return undefined;
      const both = (source: string) => [
        cites(SAILINGS, LINE.sailing, source),
        cites(EAST_QUAY, LINE.lowWater, source),
      ];
      const sources = [SURVEY, handbook, meeting];
      const edges = sources
        .flatMap(both)
        .concat(cites(NIGHT_SHIFT, LINE.nightShift, SURVEY))
        .filter(({ from, to: { note } }) => [from.note, note].includes(String(args['note'])));
      return { edges, more: false };
    };
    expect((await found(three))?.older.note).toBe(NIGHT_SHIFT);
  });

  it('sees a dispute that was written after the project was read', async () => {
    const client = ternClient(({ route, args }) => {
      if (route !== 'links' || args['note'] !== EAST_QUAY || args['direction'] !== 'both') return;
      const links = captured<LinksResult>('links', {
        ...args,
        note: 'quays/ramp-lamps.md',
      });
      for (const { name, from, to } of links.edges ?? []) {
        if (name !== 'contradicts' || !('note' in from) || !('note' in to)) continue;
        from.line_id = 'cccccccccccc';
        to.note = EAST_QUAY;
        to.line_id = LINE.lowWater;
      }
      return links;
    });
    const disputed: string[] = [];
    const onDisputed = (line: string) => disputed.push(line);
    const connection = await findConnection(client, project, ask({ onDisputed }));
    expect(connection?.older.note).toBe(NIGHT_SHIFT);
    expect(disputed).toContain(LINE.lowWater);
  });

  it('needs the vault’s whole list', async () => {
    const graph = { vault: VAULT, as_of: TODAY };
    const partial = (change: (answer: Graph) => void): Override =>
      function answer({ route, args }) {
        if (route !== 'graph' || args['as_of'] === undefined) return undefined;
        const whole = captured<Graph>('graph', graph);
        change(whole);
        return whole;
      };
    expect(await found(partial((answer) => (answer.cut = true)))).toBeUndefined();
    expect(await found(partial((answer) => (answer.more = true)))).toBeUndefined();
    expect(
      await found(
        partial((answer) => {
          answer.more = true;
          answer.cursor = 'again';
        }),
      ),
    ).toBeUndefined();
  });

  it('needs the whole list of a note’s links, and takes no pair with a direct one', async () => {
    const links = (change: (answer: LinksResult) => void): Override =>
      function answer({ route, args }) {
        if (route !== 'links' || args['direction'] !== 'both') return undefined;
        const all = captured<LinksResult>('links', args);
        change(all);
        return all;
      };
    expect(await found(links((answer) => (answer.cut = true)))).toBeUndefined();
    const endorsed = links((answer) => {
      const [edge] = answer.edges ?? [];
      if (edge && 'note' in edge.from) {
        const to = { ...edge.from, note: EAST_QUAY, line_id: LINE.lowWater };
        answer.edges?.push({ ...edge, name: 'endorses', to });
      }
    });
    expect((await found(endorsed))?.older.note).toBe(NIGHT_SHIFT);
  });
});

describe('a view of an earlier day', () => {
  it('knows nothing of a line written after it', async () => {
    const connection = await found(undefined, { day: BEFORE });
    expect(connection).toBeUndefined();
  });

  it('has a pair that only a later line links directly', async () => {
    const boat = 'b32b8b392d68';
    const later = rewrite(SAILINGS, boat, (record) => {
      record.date = record.written = '2026-12-10';
      record.valid = { from: '2026-12-10' };
    });
    const linked: Override = (call) => {
      const { route, args } = call;
      if (route === 'graph' && args['as_of'] !== undefined) {
        return captured('graph', { vault: VAULT, as_of: TODAY });
      }
      if (route !== 'links' || args['direction'] !== 'both') return later(call);
      const links = captured<LinksResult>('links', args);
      const [edge] = links.edges ?? [];
      if (edge && 'note' in edge.from) {
        const from = { ...edge.from, line_id: boat };
        links.edges?.push({ ...edge, name: 'mentions', from, to: { ...from, note: EAST_QUAY } });
      }
      return links;
    };
    expect((await found(linked, { day: '2026-12-09' }))?.older.note).toBe(EAST_QUAY);
    expect((await found(linked))?.older.note).toBe(NIGHT_SHIFT);
  });

  it('leaves links of notes that were not read to the graph of that day', async () => {
    // Since then the radio watch cites the survey too, which is one neighbour too many. Its
    // note is not in the reading, so the day of that line is not known.
    const radio = 'crew/radio.md';
    const since: Override = ({ route, args }) => {
      if (route === 'graph' && args['as_of'] !== undefined) {
        return captured('graph', { vault: VAULT, as_of: TODAY });
      }
      if (route !== 'links' || args['note'] !== SURVEY) return undefined;
      const links = captured<LinksResult>('links', args);
      const [edge] = links.edges ?? [];
      if (edge && 'note' in edge.from) {
        links.edges?.push({
          ...edge,
          from: { ...edge.from, note: radio, line_id: 'dddddddddddd' },
        });
      }
      return links;
    };
    const part = { ...project, notes: project.notes.filter(({ path }) => path !== radio) };
    // Nor is it when the note was read before the line was written.
    for (const reading of [part, project]) {
      const past = ask({ day: '2026-12-09', past: true });
      const connection = await findConnection(ternClient(since), reading, past);
      expect(connection?.older.note).toBe(EAST_QUAY);
      // Today the line counts, whoever read it.
      expect(await findConnection(ternClient(since), reading, ask())).toBeUndefined();
    }
  });

  it('looks from the cutoff and not from today', async () => {
    // The same notes on the day after the sailing was decided.
    const graph: Override = ({ route, args }) =>
      route === 'graph' && args['as_of'] === '2026-12-09'
        ? captured('graph', { vault: VAULT, as_of: TODAY })
        : undefined;
    const client = ternClient(graph);
    const connection = await findConnection(client, project, ask({ day: '2026-12-09' }));
    expect(connection?.older.note).toBe(EAST_QUAY);
    expect(client.calls.find(({ route }) => route === 'graph')?.args).toEqual({
      vault: VAULT,
      as_of: '2026-12-09',
    });
  });
});

describe('a chain', () => {
  // The recent line names the note on fog calls, and a line of that names the east quay.
  const at = (note: string, line_id: string) => ({
    vault: VAULT,
    note,
    line_id,
    checksum: checksumOf(note),
  });
  const steps = {
    first: { from: at(SAILINGS, LINE.sailing), to: at(FOG_CALLS, '') },
    second: { from: at(FOG_CALLS, LINE.skipper), to: at(EAST_QUAY, LINE.lowWater) },
  };
  const link = ({ from, to }: (typeof steps)['first'], line?: string) => ({
    kind: 'relation',
    name: 'mentions',
    depth: 1,
    from,
    to: { vault: to.vault, note: to.note, checksum: to.checksum, ...(line && { line_id: line }) },
  });
  const chain =
    (line?: string, more: Override = () => undefined): Override =>
    (call) => {
      const { route, args } = call;
      const other = more(call);
      if (other !== undefined) return other;
      if (route === 'graph' && args['as_of'] !== undefined) {
        const graph = captured<Graph>('graph', args);
        const end = ({ note }: { note: string }) => ({ vault: VAULT, note });
        graph.edges = Object.values(steps).map(({ from, to }) => ({
          kind: 'relation',
          name: 'mentions',
          from: end(from),
          to: end(to),
        }));
        return graph;
      }
      if (route !== 'links') return undefined;
      if (args['note'] === SAILINGS) return { edges: [link(steps.first)], more: false };
      if (args['note'] === FOG_CALLS) return { edges: [link(steps.second, line)], more: false };
      return { edges: [], more: false };
    };

  it('leads from the recent line through a note to the older one, with both carriers', async () => {
    const connection = await found(chain());
    expect(connection).toMatchObject({
      older: { note: EAST_QUAY },
      via: { note: FOG_CALLS, cited: false },
      suggestion: { uncertainty: { level: 'high' } },
    });
    expect(connection?.suggestion.edges?.map((e) => e.evidence[0]?.loc)).toMatchObject([
      { note: SAILINGS, line_id: LINE.sailing },
      { note: FOG_CALLS, line_id: LINE.skipper },
    ]);
  });

  it('leads on from the line its first link names, and from no other', async () => {
    const naming =
      (line: string): Override =>
      (call) => {
        const answer = chain()(call) as LinksResult | undefined;
        if (call.route === 'links' && call.args['note'] === SAILINGS) {
          for (const { to } of answer?.edges ?? []) if ('note' in to) to.line_id = line;
        }
        return answer;
      };
    expect((await found(chain(undefined, naming(LINE.skipper))))?.older.note).toBe(EAST_QUAY);
    expect(await found(chain(undefined, naming('aaaaaaaaaaaa')))).toBeUndefined();
  });

  it('is about the line it names, or about nothing', async () => {
    expect((await found(chain(LINE.lowWater)))?.older.line).toBe(LINE.lowWater);
    expect(await found(chain('aaaaaaaaaaaa'))).toBeUndefined();
  });

  it('is not good enough through a note that leads to others too', async () => {
    const busy: Override = (call) => {
      const { route, args } = call;
      if (route !== 'graph' || args['as_of'] === undefined) return undefined;
      const graph = chain()(call) as Graph;
      const end = (note: string) => ({ vault: VAULT, note });
      const from = end(FOG_CALLS);
      graph.edges.push({ kind: 'relation', name: 'mentions', from, to: end('crew/radio.md') });
      return graph;
    };
    expect(await found(chain(undefined, busy))).toBeUndefined();
  });

  it('is nothing when it leads to the same words', async () => {
    const repeat = edited(EAST_QUAY, LINE.lowWater, (read) => {
      read.text = read.text.replace(WORDS.lowWater, WORDS.sailing);
    });
    expect((await found(chain(undefined, repeat)))?.older.line).not.toBe(LINE.lowWater);
    expect(await found(chain(LINE.lowWater, repeat))).toBeUndefined();
  });

  it('looks again at the line behind its second step', async () => {
    const since: Override = ({ route, args }) => {
      if (route !== 'read' || args['note'] !== FOG_CALLS || !args['lines']) return undefined;
      const read = captured<ReadResult>('read', args);
      for (const line of read.lines ?? []) line.superseded_by = [line.loc];
      return read;
    };
    expect(await found(chain(undefined, since))).toBeUndefined();
  });

  it('needs a line in effect behind its second step', async () => {
    const gone = rewrite(FOG_CALLS, LINE.skipper, (record) => {
      record.superseded_by = [{ ...record.loc, line_id: 'aaaaaaaaaaaa' }];
      record.valid = { from: '2026-11-20', to: '2026-12-01' };
    });
    expect(await found(chain(undefined, gone))).toBeUndefined();
  });
});
