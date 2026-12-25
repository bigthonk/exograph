import { expect, it } from 'vitest';

import type { Graph, Session } from '../../api/generated';
import { rulesOf } from '../../briefing/rediscovery/exclusions';
import {
  HIDDEN,
  SCOPES,
  SESSION,
  SMALL,
  SOURCE,
  TODAY,
  VAULT,
  World,
} from '../../recap/review/testing';
import { shareReader } from './read';
import { noteKey, publicModels } from './selection';

const ENDS = { before: '2026-12-20', after: TODAY };
const NONE = rulesOf({});
const signal = () => new AbortController().signal;

it('lists every page of the recap’s projects on both days, and only reads', async () => {
  const world = new World();
  const reading = await shareReader(world.api, SCOPES)(ENDS, NONE, SESSION, signal());
  expect(reading.before.complete && reading.after.complete).toBe(true);
  expect(reading.after.notes).toHaveLength(96);
  expect(reading.before.notes.filter((n) => n.valid_lines > 0)).toHaveLength(41);
  expect(world.calls.filter((call) => call === `graph ${VAULT} ${TODAY}`)).toHaveLength(3);
  expect(world.calls.at(0)).toBe('session');
  expect(world.calls.at(-1)).toBe('session');
});

it('does not ask for a project out of reach', async () => {
  const world = new World();
  const scopes = [...SCOPES, { vault: HIDDEN, folder: null }];
  const reading = await shareReader(world.api, scopes)(ENDS, NONE, SESSION, signal());
  expect(world.calls.join()).not.toContain(HIDDEN);
  expect(reading.after.complete).toBe(true);
});

it('counts a note once when a project lies in another', async () => {
  const scopes = [
    { vault: VAULT, folder: null },
    { vault: VAULT, folder: 'canary-old' },
  ];
  const reading = await shareReader(new World().api, scopes)(ENDS, NONE, SESSION, signal());
  expect(reading.after.notes).toHaveLength(70);
  expect(reading.after.complete).toBe(true);
});

const vaultOf = (graph: Graph) => {
  const [vault] = graph.vaults;
  if (!vault) throw new Error('no vault');
  return vault;
};
it.each<[string, (graph: Graph) => Graph]>([
  ['a shortened answer', (g) => ({ ...g, cut: true })],
  ['a shortened vault', (g) => ({ ...g, vaults: [{ ...vaultOf(g), cut: true }] })],
  ['another vault', (g) => ({ ...g, vaults: [{ ...vaultOf(g), id: 'org-other' }] })],
  ['another day', (g) => ({ ...g, resolved: { input: TODAY, date: '2020-01-01' } })],
  [
    'no day',
    (g) => {
      const { resolved: day, ...rest } = g;
      return day ? rest : g;
    },
  ],
  ['a page that comes again', (g) => (g.more ? { ...g, cursor: '25' } : g)],
  [
    'more without a way to it',
    (g) => {
      const { cursor: next, ...rest } = g;
      return next ? rest : g;
    },
  ],
  ['fewer notes than it counts', (g) => ({ ...g, vaults: [{ ...vaultOf(g), notes: 99 }] })],
])('calls a listing with %s incomplete', async (_name, change) => {
  const world = new World();
  world.change = change;
  const reading = await shareReader(world.api, SCOPES)(ENDS, NONE, SESSION, signal());
  expect(reading.after.complete).toBe(false);
});

it('stops at its limit of pages, and calls that incomplete', async () => {
  const reading = await shareReader(new World().api, SCOPES, { pages: 2, texts: 9, spans: 9 })(
    ENDS,
    NONE,
    SESSION,
    signal(),
  );
  expect(reading.after.complete).toBe(false);
});

it('gives nothing when access ends between two pages, or another viewer answers', async () => {
  const world = new World();
  world.change = (graph) => {
    world.revoke(VAULT);
    return graph;
  };
  // The reach is the news, and the refusal that came of it is not repeated.
  const refused = await shareReader(world.api, SCOPES)(ENDS, NONE, SESSION, signal());
  expect(refused.session.vaults.read).not.toContain(VAULT);
  expect(refused.after).toMatchObject({ notes: [], complete: false });

  // Every list was answered whole, and then the reach was another one.
  const late = new World();
  late.change = (graph) => {
    if (late.calls.at(-1) === `graph org ${TODAY}`) late.revoke(VAULT);
    return graph;
  };
  const past = await shareReader(late.api, SCOPES)(ENDS, NONE, SESSION, signal());
  expect(past.after.notes).not.toHaveLength(0);
  expect(past.before.complete || past.after.complete).toBe(false);

  // With the same reach, a refusal is only that.
  const down = new World();
  down.change = () => {
    throw new Error('gone');
  };
  await expect(shareReader(down.api, SCOPES)(ENDS, NONE, SESSION, signal())).rejects.toThrow(
    'gone',
  );

  const other = new World();
  other.change = (graph) => {
    const { caller } = other.session;
    other.session = { ...other.session, caller: { ...caller, actor: 'person:bob' } };
    return graph;
  };
  await expect(shareReader(other.api, SCOPES)(ENDS, NONE, SESSION, signal())).rejects.toThrow();
  expect(other.calls.at(-1)).toBe('session');
});

it.each<[string, Partial<Session>]>([
  ['person', { caller: { ...SESSION.caller, actor: 'person:bob' } }],
  ['chain', { caller: { ...SESSION.caller, chain: ['person:bob', 'person:alice'] } }],
  ['mode', { mode: 'local' }],
])('lists and reads nothing for a session of another %s', async (_name, change) => {
  const world = new World();
  world.session = { ...SESSION, ...change };
  const heard: Session[] = [];
  const words = rulesOf({ words: ['zebra'] });
  const read = shareReader(world.api, SCOPES)(ENDS, words, SESSION, signal(), (now) => {
    heard.push(now);
  });
  await expect(read).rejects.toThrow();
  expect(world.calls).toEqual(['session']);
  expect(heard).toEqual([world.session]);
});

it('stops asking when it is cancelled', async () => {
  const world = new World();
  const stop = new AbortController();
  world.change = (graph) => {
    stop.abort();
    return graph;
  };
  await expect(shareReader(world.api, SCOPES)(ENDS, NONE, SESSION, stop.signal)).rejects.toThrow();
  expect(world.calls).toHaveLength(3);
});

it.each([true, false])(
  'calls it incomplete when two projects tell a note apart (%s)',
  async (cut) => {
    const scopes = [
      { vault: VAULT, folder: null },
      { vault: VAULT, folder: 'canary-old' },
    ];
    const world = new World();
    const get = world.api.get;
    world.api.get = (async (route: 'graph', query: { folder?: string }) => {
      const graph = await get(route, query);
      if ((query.folder === undefined) === cut)
        for (const { folders } of graph.vaults)
          for (const { notes } of folders ?? []) for (const note of notes) note.cut = true;
      return graph;
    }) as typeof get;
    const reading = await shareReader(world.api, scopes)(ENDS, NONE, SESSION, signal());
    expect(reading.after.complete).toBe(false);
  },
);

/** Ten notes, the least that is ever drawn, of which one is another. */
function ten(change: Partial<World['notes'][number]>) {
  const world = new World();
  world.notes = Array.from({ length: 10 }, (_, i) => ({
    vault: VAULT,
    path: `plain/note-${i}.md`,
    since: '2024-05-02',
    title: 'Plain',
    ...(i === 3 ? change : {}),
  }));
  return world;
}
it.each([
  ['word in its text', { words: ['salary'] }, { text: '- [fact] Salary adjustment approved' }],
  ['word in its title', { words: ['salary'] }, { title: 'SALARY' }],
  ['word in the title of what it cites', { words: ['salary'] }, { cites: SOURCE.path }],
  ['title nobody told', { words: ['zebra'] }, { cites: 'sources/unlisted.md' }],
  ['source by its path', { notes: [SOURCE.path] }, { cites: SOURCE.path }],
  ['source by its folder', { folders: ['sources'] }, { cites: SOURCE.path }],
  ['link by its path', { folders: ['people'] }, { links: 'people/bob.md', text: 'See [[Bob]]' }],
  ['source by its title alone', { folders: ['sources'] }, { text: 'See [[Canary salary call]]' }],
  ['title behind a path', { words: ['salary'] }, { text: 'See [[sources/canary-call.md#^a]]' }],
  ['link that leads nowhere', { folders: ['people'] }, { text: '- [fact] So src:[[people/bob]]' }],
])('does not count a note for an excluded %s', async (_name, exclusions, change) => {
  const whole = await shareReader(ten(change).api, SCOPES)(ENDS, NONE, SESSION, signal());
  expect(publicModels(whole, new Set([VAULT])).after?.band).toBe('10–49');
  const reading = await shareReader(ten(change).api, SCOPES)(
    ENDS,
    rulesOf(exclusions),
    SESSION,
    signal(),
  );
  expect([...reading.after.excluded]).toEqual([noteKey(VAULT, 'plain/note-3.md')]);
  expect(publicModels(reading, new Set([VAULT]))).toEqual({ before: null, after: null });
});

it('reads no text without a word, note or folder to look for', async () => {
  const world = new World();
  const rules = rulesOf({ categories: ['canary-salary'] });
  const reading = await shareReader(world.api, SCOPES)(ENDS, rules, SESSION, signal());
  expect(world.calls.filter((call) => call.startsWith('read'))).toEqual([]);
  expect(reading.after.excluded.size).toBeGreaterThan(0);
});

it('looks through a long note to its end, and does not count one it cannot', async () => {
  const words = rulesOf({ words: ['salary'] });
  const world = ten({ text: 'first' });
  let asked = 0;
  world.changeText = (read) => {
    if (read.text !== 'first') return read;
    asked += 1;
    return asked === 2
      ? { ...read, text: 'the salary' }
      : { ...read, truncated: true, next: [401, 800] };
  };
  const found = await shareReader(world.api, SCOPES)(ENDS, words, SESSION, signal());
  expect([found.after.excluded.size, found.after.unchecked.size]).toEqual([1, 0]);

  const unsure = async (
    change: World['changeText'],
    budget = { pages: 9, texts: 99, spans: 3 },
  ) => {
    const other = ten({});
    other.changeText = change;
    const reading = await shareReader(other.api, SCOPES, budget)(ENDS, words, SESSION, signal());
    expect(publicModels(reading, new Set([VAULT])).after).toBeNull();
    return reading.after.unchecked.size;
  };
  expect(await unsure((read) => ({ ...read, cut: true }))).toBe(10);
  expect(await unsure((read) => ({ ...read, truncated: true }))).toBe(10);
  expect(await unsure((read) => ({ ...read, truncated: true, next: [2, 3] }))).toBe(10);
  expect(await unsure((read) => ({ ...read, text: 'See [[Nobody knows]]' }))).toBe(10);
  expect(await unsure((read) => read, { pages: 9, texts: 7, spans: 3 })).toBe(3);
});

it('finds an excluded phrase or link that goes over from one span to the next', async () => {
  for (const [first, second, exclusions] of [
    ['- [fact] the salary', 'adjustment', { words: ['salary adjustment'] }],
    ['- [fact] So src:[[people/', 'bob]]', { folders: ['people'] }],
  ] as const) {
    const world = ten({ text: 'long' });
    let asked = 0;
    world.changeText = (read) => {
      if (read.text !== 'long') return read;
      asked += 1;
      return asked === 1
        ? { ...read, text: first, truncated: true, next: [2, 3] }
        : { ...read, text: second };
    };
    const reading = await shareReader(world.api, SCOPES)(
      ENDS,
      rulesOf(exclusions),
      SESSION,
      signal(),
    );
    expect(reading.after.excluded.size).toBe(1);
  }
});

it('calls it incomplete when a source has two titles in one listing', async () => {
  const scopes = [
    { vault: VAULT, folder: null },
    { vault: VAULT, folder: 'plain' },
  ];
  const world = ten({ cites: SOURCE.path });
  const rules = rulesOf({ words: ['salary'] });
  expect(
    (await shareReader(world.api, scopes)(ENDS, rules, SESSION, signal())).after.complete,
  ).toBe(true);
  const { get } = world.api;
  world.api.get = (async (route: 'graph', query: { folder?: string }) => {
    const graph = await get(route, query);
    if (query.folder === undefined) return graph;
    const renamed = { ...SOURCE, title: 'Quarterly review' };
    return { ...graph, vaults: graph.vaults.map((v) => ({ ...v, sources: [renamed] })) };
  }) as typeof get;
  const reading = await shareReader(world.api, scopes)(ENDS, rules, SESSION, signal());
  expect(reading.after.complete).toBe(false);
});

it('tells projects apart, in any order', () => {
  const { api } = new World();
  const of = (...folders: (string | null)[]) =>
    shareReader(
      api,
      folders.map((folder) => ({ vault: VAULT, folder })),
    ).projects;
  expect(of('a', 'b')).toBe(of('b', 'a', 'a'));
  expect(new Set([of('a'), of('b'), of(null)]).size).toBe(3);
});

it('asks for no more texts once one of them fails', async () => {
  const world = ten({});
  world.notes = Array.from({ length: 80 }, (_, i) => ({
    ...{ vault: VAULT, path: `plain/note-${i}.md`, since: '2024-05-02', title: 'Plain' },
  }));
  let asked = 0;
  world.changeText = (read) => {
    asked += 1;
    if (asked === 2) throw new Error('gone');
    return read;
  };
  const words = rulesOf({ words: ['salary'] });
  await expect(shareReader(world.api, SCOPES)(ENDS, words, SESSION, signal())).rejects.toThrow(
    'gone',
  );
  const { length } = world.calls;
  expect(asked).toBeLessThanOrEqual(8);
  await new Promise((done) => setTimeout(done, 20));
  expect(world.calls).toHaveLength(length);
});

it('tells of each session at once, also when the rest fails, and of none once stopped', async () => {
  const world = new World();
  world.revoke(VAULT);
  world.change = () => {
    throw new Error('gone');
  };
  const heard: string[][] = [];
  const stop = new AbortController();
  const read = () =>
    shareReader(world.api, SCOPES)(ENDS, NONE, SESSION, stop.signal, ({ vaults }) => {
      heard.push([...vaults.read]);
    });
  await expect(read()).rejects.toThrow('gone');
  expect(heard).toEqual([
    [SMALL, 'org'],
    [SMALL, 'org'],
  ]);
  // An answer that was on its way when the work was stopped is old news.
  const { session } = world.api;
  world.api.session = async () => {
    const answer = await session();
    stop.abort();
    return answer;
  };
  await expect(read()).rejects.toThrow();
  expect(heard).toHaveLength(2);
});

it('does not count a note that changed between two spans of it', async () => {
  const words = rulesOf({ words: ['salary'] });
  const of = async (second: string) => {
    const world = ten({ text: 'long' });
    let asked = 0;
    world.changeText = (read) => {
      if (read.text !== 'long') return read;
      asked += 1;
      const loc = { ...read.loc, checksum: asked === 1 ? 'one' : second };
      return asked === 1 ? { ...read, loc, truncated: true, next: [2, 3] } : { ...read, loc };
    };
    const { after } = await shareReader(world.api, SCOPES)(ENDS, words, SESSION, signal());
    return after.unchecked.size;
  };
  expect([await of('one'), await of('two')]).toEqual([0, 1]);
});

it('goes on with no span of a long note once another note failed', async () => {
  const world = ten({});
  const { call } = world.api;
  let asked = 0;
  world.api.call = (async (...args: Parameters<typeof call>) => {
    asked += 1;
    const first = asked === 1;
    const read = (await call(...args)) as object;
    if (first) throw new Error('gone');
    // The others answer after the failure, each with more to ask for.
    await new Promise((done) => setTimeout(done, 5));
    return { ...read, truncated: true, next: [2, 3] };
  }) as unknown as typeof call;
  const words = rulesOf({ words: ['salary'] });
  await expect(shareReader(world.api, SCOPES)(ENDS, words, SESSION, signal())).rejects.toThrow(
    'gone',
  );
  await new Promise((done) => setTimeout(done, 30));
  expect(asked).toBe(4);
});
