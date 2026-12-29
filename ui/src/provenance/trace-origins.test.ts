import { describe, expect, it } from 'vitest';

import lift from '../../../examples/source-lineage/lift.jsonl?raw';
import { ApiError, type ApiClient } from '../api/client';
import type { Drift, Link } from '../api/generated';
import {
  AccessEnded,
  MAX_CALLS,
  isNote,
  originsMeaning,
  originsSentence,
  traceOrigins,
  type OriginCount,
  type Path,
} from './trace-origins';
import {
  citedClient,
  citingVault,
  edgesKey,
  lineIdOf,
  lineOf,
  recordedVault,
  type Citing,
  type CitedCall,
  type CitedVault,
} from './testing';

const names = (path: Path) =>
  path.map(({ loc }) => (isNote(loc) ? loc.note : 'path' in loc ? loc.path : loc.commit));

/** Origins as `{ name: paths }`, gaps as `reason place`. */
function brief(count: OriginCount) {
  return {
    origins: Object.fromEntries(
      count.origins.map((o): [string, number] => [
        names([{ via: 'src', loc: o.loc, at: [] }])[0] ?? '',
        o.paths.length,
      ]),
    ),
    gaps: count.gaps.map((g) => `${g.reason} ${names(g.paths[0] ?? fail()).at(-1) ?? ''}`).sort(),
  };
}
function fail(): never {
  throw new Error('a gap without a path');
}

function trace(api: ApiClient, vault: CitedVault, note: string, which: string | number = 0) {
  const { line, raw } = lineOf(vault, note, which);
  return traceOrigins(api, line, raw, new AbortController().signal);
}
const count = (vault: CitedVault, note = 'a.md', which: string | number = 0) =>
  trace(citedClient(vault), vault, note, which);

describe('the recorded walk of examples/source-lineage', () => {
  const vault = recordedVault(lift);

  it('counts five paths to two origins, four of them to the notice', async () => {
    const client = citedClient(vault);
    const found = await trace(client, vault, 'claims.md', '41dd9bed37a1');
    expect(brief(found)).toEqual({
      origins: { 'sources/notice.md': 4, 'sources/visit.md': 1 },
      gaps: [],
    });
    expect(found.origins[0]?.paths.map(names).sort()).toEqual([
      ['claims.md', 'digest.md', 'sources/notice.md'],
      ['claims.md', 'paper.md', 'sources/notice.md'],
      ['claims.md', 'scout.md', 'digest.md', 'sources/notice.md'],
      ['claims.md', 'sources/notice.md'],
    ]);
    expect(originsSentence(found)).toBe('5 citation paths lead to 2 recorded origins.');
    expect(originsMeaning(found)).toBe(
      'Paths that end at one origin repeat it: they are not separate confirmations. ' +
        'Separate origins are not proven independent: one can repeat another without a link that says so.',
    );
    // `links` for the line and for each of three notes, one `read` for the line, for each
    // of the five names cited, which is all the two sources need, and for each of the
    // notes. At the end, who may read.
    expect(client.asked).toHaveLength(14);
    // What was served to a writer is never asked for, so never counted.
    expect(JSON.stringify(client.asked)).not.toContain('evidence');
  });

  it('counts one origin that three paths repeat', async () => {
    const found = await count(vault, 'claims.md', '95dc972e5f14');
    expect(brief(found)).toEqual({ origins: { 'sources/notice.md': 3 }, gaps: [] });
    expect(originsSentence(found)).toBe('3 citation paths lead to the same recorded origin.');
    expect(originsMeaning(found)).not.toContain('Separate origins');
  });

  it('keeps what it found of a partial graph, and says where the rest stopped', async () => {
    const found = await count(vault, 'claims.md', '0491b7b99873');
    expect(brief(found)).toEqual({
      origins: { 'sources/visit.md': 1 },
      gaps: ['cycle loop.md', 'unresolved claims.md'],
    });
    expect(found.gaps.map((g) => g.paths.map(names))).toContainEqual([
      ['claims.md', 'loop.md', 'back.md', 'loop.md'],
    ]);
    expect(found.complete).toBe(false);
    expect(originsSentence(found)).toBe(
      'Incomplete: 1 citation path leads to 1 recorded origin so far.',
    );
  });

  it('follows an endorsement to the line it names, and to no other line of the note', async () => {
    const found = await count(vault, 'review.md', '202c8133b040');
    expect(brief(found)).toEqual({ origins: { 'sources/notice.md': 3 }, gaps: [] });
    expect(found.origins[0]?.paths.every(([, hop]) => hop?.via === 'endorses')).toBe(true);
  });
});

describe('a line cited by name and by id', () => {
  /** `a` cites the one line of `b` by its id, and `c`, which cites the note `b`. */
  const byId = () => {
    const vault = citingVault({ a: ['b', 'c'], b: ['sources/x'], c: ['b'] });
    const id = lineIdOf('b');
    const read = vault.reads.get('a.md') ?? fail();
    read.text = read.text.replace('[[b]]', `[[b#^${id}]]`);
    const edge = vault.edges.get(edgesKey('a.md', lineIdOf('a')))?.[0] ?? fail();
    edge.to = lineOf(vault, 'b.md').line.loc;
    return vault;
  };

  it('is one line: its links are asked for once, and both paths go through it', async () => {
    const vault = byId();
    const client = citedClient(vault);
    expect(brief(await trace(client, vault, 'a.md'))).toEqual({
      origins: { 'sources/x.md': 2 },
      gaps: [],
    });
    const links = client.asked.filter(({ tool, note }) => tool === 'links' && note === 'b.md');
    expect(links).toHaveLength(1);
  });
});

describe('a line whose text does not show its citations', () => {
  it('is followed to a line, though not known to be cited by its id', async () => {
    const vault = citingVault({ a: ['b'], b: ['sources/x'] });
    (vault.reads.get('a.md') ?? fail()).text = '# a\n\n- [fact] a says so\n';
    const edge = vault.edges.get(edgesKey('a.md', lineIdOf('a')))?.[0] ?? fail();
    edge.to = lineOf(vault, 'b.md').line.loc;
    expect(brief(await count(vault))).toEqual({ origins: { 'sources/x.md': 1 }, gaps: [] });
  });
});

describe('what counts as one origin', () => {
  it('is one source, cited at two places of it', async () => {
    const vault = citingVault({ a: ['sources/x'] });
    const { line } = lineOf(vault, 'a.md');
    line.sources = ['m1', 'm4'].map((at) => ({ target: 'sources/x', at, resolved: true }));
    const found = await count(vault);
    expect(brief(found)).toEqual({ origins: { 'sources/x.md': 1 }, gaps: [] });
    expect(found.origins[0]?.paths[0]?.at(-1)?.at).toEqual(['m1', 'm4']);
    expect(originsSentence(found)).toBe('1 citation path leads to 1 recorded origin.');
    expect(originsMeaning(found)).toBe('');
  });

  it('is shown at the place that each line of it is cited for', async () => {
    const vault = citingVault({ a: ['b', 'b'], b: [['sources/x'], ['sources/y']] });
    const { line } = lineOf(vault, 'a.md');
    line.sources = ['m1', 'm9'].map((at) => ({ target: 'b', at, resolved: true }));
    const ids = [lineIdOf('b', 0), lineIdOf('b', 1)];
    const read = vault.reads.get('a.md') ?? fail();
    read.text = `# a\n\n- [fact] so src:[[b#^${ids[0] ?? ''}]] @m1 src:[[b#^${ids[1] ?? ''}]] @m9\n`;
    vault.edges.get(edgesKey('a.md', lineIdOf('a')))?.forEach((edge, i) => {
      edge.to = lineOf(vault, 'b.md', i).line.loc;
    });
    const found = await count(vault);
    expect(found.complete).toBe(true);
    expect(
      Object.fromEntries(
        found.origins.map((o) => [
          names([{ via: 'src', loc: o.loc, at: [] }])[0],
          o.paths[0]?.[1]?.at,
        ]),
      ),
    ).toEqual({ 'sources/x.md': ['m1'], 'sources/y.md': ['m9'] });
  });

  const pin = (vault: CitedVault, places: Array<{ path?: string; at: number; commit: string }>) => {
    const { line } = lineOf(vault, 'a.md');
    const links = places.map(({ path, at, commit }): Link => {
      const oid = commit.repeat(40);
      const anchor = path ? `code://r/${path}#L${String(at)}@${oid}` : `code://r@${oid}`;
      const drift: Drift = { anchor, line: 3, drift: 'changed', basis: 'lines' };
      line.anchors.push(drift);
      return {
        kind: 'anchor',
        from: line.loc,
        to: { repo: 'r', commit: oid, ...(path ? { path, lines: [at, at] } : {}) },
        depth: 1,
        drift,
      };
    });
    vault.edges.get(edgesKey('a.md', line.loc.line_id ?? ''))?.push(...links);
  };

  it('is one file, whatever span or revision of it is pinned; a whole commit is its own', async () => {
    const vault = citingVault({ a: [] });
    pin(vault, [
      { path: 'x.rs', at: 1, commit: 'a' },
      { path: 'x.rs', at: 9, commit: 'b' },
      { path: 'y.rs', at: 1, commit: 'a' },
      { at: 0, commit: 'a' },
    ]);
    const found = await count(vault);
    expect(brief(found).origins).toEqual({ 'x.rs': 2, 'y.rs': 1, ['a'.repeat(40)]: 1 });
    expect(found.origins[0]?.versions).toEqual(['a'.repeat(40), 'b'.repeat(40)]);
    expect(found.complete).toBe(true);
  });

  it('is not a file the line does not cite, whatever the links say', async () => {
    const vault = citingVault({ a: [] });
    pin(vault, [
      { path: 'x.rs', at: 1, commit: 'a' },
      { path: 'y.rs', at: 1, commit: 'a' },
    ]);
    lineOf(vault, 'a.md').line.anchors.pop();
    expect(brief(await count(vault))).toEqual({ origins: { 'x.rs': 1 }, gaps: ['mismatch a.md'] });
  });

  it.each([
    ['src', 'endorses'],
    ['endorses', 'src'],
  ])('is reached by one path through a line both cited and endorsed (%s, %s)', async (...via) => {
    const vault = citingVault({ a: ['b'], b: ['sources/x'] });
    const { line } = lineOf(vault, 'a.md');
    const target = lineOf(vault, 'b.md').line.loc;
    const id = lineIdOf('b');
    const read = vault.reads.get('a.md') ?? fail();
    read.text = `# a\n\n- [endorsed] so src:[[b#^${id}]] [[b#^${id}]]\n`;
    line.pointers = [{ type: 'endorses', target: 'b', line_id: id, resolved: true }];
    vault.edges.set(
      edgesKey('a.md', lineIdOf('a')),
      via.map((name) => ({
        kind: 'relation',
        name,
        from: line.loc,
        to: target,
        depth: 1,
      })),
    );
    const found = await count(vault);
    expect(brief(found)).toEqual({ origins: { 'sources/x.md': 1 }, gaps: [] });
    // Said to be cited, which is the plainer of the two.
    expect(found.origins[0]?.paths[0]?.[1]?.via).toBe('src');
  });

  it('is not code that is not available here', async () => {
    const vault = citingVault({ a: ['sources/x'] });
    pin(vault, [{ path: 'x.rs', at: 1, commit: 'a' }]);
    for (const { drift } of vault.edges.get(edgesKey('a.md', lineIdOf('a'))) ?? []) {
      if (drift) drift.drift = 'unresolved';
    }
    expect(brief(await count(vault))).toEqual({
      origins: { 'sources/x.md': 1 },
      gaps: ['code a.md'],
    });
  });
});

describe('what makes an answer incomplete', () => {
  /** `a` cites a source and `b`; `b` cites the same source, until `edit` changes something. */
  const partial = async (edit: (vault: CitedVault) => void) => {
    const vault = citingVault({ a: ['b', 'sources/x'], b: ['sources/x'] });
    edit(vault);
    return brief(await count(vault));
  };
  const read = (vault: CitedVault, note = 'b.md') => vault.reads.get(note) ?? fail();
  const edges = (vault: CitedVault, name = 'b') =>
    vault.edges.get(edgesKey(`${name}.md`, lineIdOf(name))) ?? fail();

  it('nothing, when each citation is followed to its end', async () => {
    expect(await partial(() => undefined)).toEqual({ origins: { 'sources/x.md': 2 }, gaps: [] });
  });

  it.each<[string, (vault: CitedVault) => void, string]>([
    ['a note that is gone', (v) => v.reads.delete('b.md'), 'unread b.md'],
    [
      'a note with several lines',
      (v) => read(v).lines?.push(lineOf(v, 'a.md').line),
      'several b.md',
    ],
    ['a note with no line', (v) => (read(v).lines = []), 'empty b.md'],
    ['a note too long to read', (v) => (read(v).truncated = true), 'long b.md'],
    ['a shortened note', (v) => (read(v).cut = true), 'cut b.md'],
    [
      'a shortened line',
      (v) => (lineOf(v, 'b.md').line.author = { ...lineOf(v, 'b.md').line.author, cut: true }),
      'cut b.md',
    ],
    ['a shortened list of links', (v) => ((edges(v)[0] ?? fail()).cut = true), 'cut b.md'],
    [
      'another version of the note than the link gave',
      (v) => (read(v).loc = { ...read(v).loc, checksum: 'sha256:new' } as never),
      'changed b.md',
    ],
    [
      'links of another version than the note read',
      (v) =>
        ((edges(v)[0] ?? fail()).from = { ...lineOf(v, 'b.md').line.loc, checksum: 'sha256:new' }),
      'changed b.md',
    ],
    [
      'a line that cites nothing',
      (v) => {
        lineOf(v, 'b.md').line.sources = [];
        v.edges.set(edgesKey('b.md', lineIdOf('b')), []);
      },
      'bare b.md',
    ],
    [
      'a line on its owner’s word',
      (v) => {
        Object.assign(lineOf(v, 'b.md').line, { sources: [], unsourced: 'call 2026-12-01' });
        v.edges.set(edgesKey('b.md', lineIdOf('b')), []);
      },
      'own b.md',
    ],
    [
      'a citation with no link',
      (v) => v.edges.set(edgesKey('b.md', lineIdOf('b')), []),
      'mismatch b.md',
    ],
    [
      'a citation that does not resolve',
      (v) => lineOf(v, 'b.md').line.sources.push({ target: 'Gone', resolved: false }),
      'unresolved b.md',
    ],
  ])('%s', async (_, edit, gap) => {
    const found = await partial(edit);
    expect(found.gaps).toEqual([gap]);
    expect(found.origins).toHaveProperty(['sources/x.md']);
  });

  it('a source in two versions: neither is passed off as the other', async () => {
    const found = await partial((v) => {
      (edges(v)[0] ?? fail()).to = {
        vault: 'org',
        note: 'sources/x.md',
        checksum: 'sha256:old',
      };
    });
    expect(found).toEqual({ origins: { 'sources/x.md': 1 }, gaps: ['changed b.md'] });
  });

  it('a link into another vault, of which nothing is said', async () => {
    const vault = citingVault({ a: ['sources/x'] });
    (edges(vault, 'a')[0] ?? fail()).to = {
      vault: 'person/mallory',
      note: 'sources/secret.md',
      checksum: 'sha256:0',
    };
    const client = citedClient(vault);
    const found = await trace(client, vault, 'a.md');
    expect(brief(found)).toEqual({ origins: {}, gaps: ['changed a.md', 'mismatch a.md'] });
    expect(JSON.stringify([found, client.asked])).not.toMatch(/mallory|secret/);
    expect(originsSentence(found)).toBe('Incomplete: no path was followed to a recorded origin.');
  });

  it('a citation of a line since edited, though another line of that note is cited too', async () => {
    const vault = citingVault({ a: ['b'], b: ['sources/x'] });
    const { line } = lineOf(vault, 'a.md');
    const read = vault.reads.get('a.md') ?? fail();
    read.text = `# a\n\n- [fact] a says so src:[[b#^${lineIdOf('b')}]] src:[[b#^${'0'.repeat(12)}]]\n`;
    line.sources = [1, 2].map(() => ({ target: 'b', resolved: true }));
    (edges(vault, 'a')[0] ?? fail()).to = lineOf(vault, 'b.md').line.loc;
    expect(brief(await count(vault))).toEqual({
      origins: { 'sources/x.md': 1 },
      gaps: ['mismatch a.md'],
    });
  });

  it('the same, when the text does not tell which of the two citations has the link', async () => {
    const vault = citingVault({ a: ['b'], b: ['sources/x'] });
    const { line } = lineOf(vault, 'a.md');
    const read = vault.reads.get('a.md') ?? fail();
    // The server takes `[[ ]]` for no citation, so the text has one more than the record.
    read.text = `# a\n\n- [fact] a says so src:[[b#^${lineIdOf('b')}]] @m1 src:[[b#^${'0'.repeat(12)}]] @m2 src:[[ ]]\n`;
    line.sources = ['m1', 'm2'].map((at) => ({ target: 'b', at, resolved: true }));
    (edges(vault, 'a')[0] ?? fail()).to = lineOf(vault, 'b.md').line.loc;
    const found = await count(vault);
    expect(brief(found)).toEqual({ origins: { 'sources/x.md': 1 }, gaps: ['mismatch a.md'] });
    // Neither place is put on the one link, which is of one of them only.
    expect(found.origins[0]?.paths[0]?.map((hop) => hop.at)).toEqual([[], [], []]);
    expect(found.complete).toBe(false);
  });
});

describe('a citation by name', () => {
  type Named = [name: string, leadsTo: string, lineId?: string];
  /** `a` cites each name, and `links` lead where given; `titles` holds what notes are called. */
  const naming = (cited: Named[], titles: Record<string, string> = {}, citing: Citing = {}) => {
    const vault = citingVault({ a: cited.map(([, to]) => to), ...citing });
    const { line } = lineOf(vault, 'a.md');
    line.sources = cited.map(([target]) => ({ target, resolved: true }));
    const text = cited.map(([name, , id]) => ` src:[[${name}${id ? `#^${id}` : ''}]]`).join('');
    (vault.reads.get('a.md') ?? fail()).text = `# a\n\n- [fact] a says so${text}\n`;
    cited.forEach(([, to, id], i) => {
      const edge = vault.edges.get(edgesKey('a.md', lineIdOf('a')))?.[i] ?? fail();
      if (id) edge.to = lineOf(vault, `${to}.md`, id).line.loc;
    });
    for (const [name, title] of Object.entries(titles)) {
      const note = `${name}.md`;
      const known = vault.reads.get(note);
      vault.reads.set(note, {
        truncated: false,
        loc: { vault: 'org', note, checksum: `sha256:${name}` },
        ...known,
        text: (known?.text ?? '# x\n').replace(/^# .*/, `# ${title}`),
      });
    }
    return vault;
  };
  const answer = async (...args: Parameters<typeof naming>) => brief(await count(naming(...args)));
  const whole = { origins: { 'sources/x.md': 1 }, gaps: [] };
  const unsure = { origins: { 'sources/x.md': 1 }, gaps: ['ambiguous a.md'] };

  it('is followed as linked, and not called whole when several sources have the title', async () => {
    const titles = { 'sources/x': 'Notice', 'sources/y': 'Notice' };
    expect(await answer([['Notice', 'sources/x']], titles)).toEqual(unsure);
  });

  it('means the one source among several notes, which a citation prefers', async () => {
    const titles = { 'sources/x': 'Notice', n: 'Notice' };
    expect(await answer([['Notice', 'sources/x']], titles)).toEqual(whole);
  });

  it('is found by a heading of the note and by its file name, which `read` knows neither of', async () => {
    const titles = { 'sources/x': 'Notice' };
    for (const name of ['Notice#Closure', 'x', 'x#Closure', './sources/x.md']) {
      const vault = naming([[name, 'sources/x']], titles);
      expect(brief(await count(vault)), name).toEqual(whole);
    }
  });

  it('is not certain by a file name that two sources have', async () => {
    const titles = { 'sources/x': 'Monday', 'sources/b/x': 'Tuesday' };
    expect(await answer([['x', 'sources/x']], titles)).toEqual(unsure);
    // A file whose name only ends the same is another name.
    expect(
      await answer([['x', 'sources/x']], { 'sources/x': 'Monday', 'sources/b/ax': 'Tuesday' }),
    ).toEqual(whole);
    // Nor when it is one of their titles as well, in another case.
    expect(
      await answer([['x', 'sources/x']], { 'sources/x': 'X', 'sources/b/x': 'Tuesday' }),
    ).toEqual(unsure);
    // Whatever other notes have that title in another case.
    expect(
      await answer([['x', 'sources/x']], { 'sources/x': 'X', 'sources/b/x': 'Tuesday', n: 'X' }),
    ).toEqual(unsure);
    // Nor when the list of them was too long to be read whole.
    const many = Array.from({ length: 50 }, (_, i): [string, string] => [
      `n${String(i)}/x`,
      'Other',
    ]);
    expect(
      await answer([['x', 'sources/x']], { 'sources/x': 'Monday', ...Object.fromEntries(many) }),
    ).toEqual(unsure);
  });

  it('is not said to be of several notes when the list of file names was cut short', async () => {
    const others = Array.from({ length: 51 }, (_, i): [string, string] => [
      `C${String(i)}`,
      'Other',
    ]);
    const titles = { 'sources/C++': 'Compiler', ...Object.fromEntries(others) };
    expect(await answer([['C++', 'sources/C++']], titles)).toEqual({
      origins: { 'sources/C++.md': 1 },
      gaps: ['lookup a.md'],
    });
  });

  it('is compared as written, whatever a glob makes of it', async () => {
    const titles = { 'sources/x+[y]': 'Monday', 'sources/b/x-y': 'Tuesday' };
    expect(await answer([['x+[y]', 'sources/x+[y]']], titles)).toEqual({
      origins: { 'sources/x+[y].md': 1 },
      gaps: [],
    });
  });

  it('means the title as written before any file name, also a title in the frontmatter', async () => {
    const vault = naming([['x', 'sources/a']], { 'sources/a': '', 'sources/b/x': 'Other' });
    (vault.reads.get('sources/a.md') ?? fail()).text = '---\ntitle: x\n---\n\nWords.\n';
    expect(brief(await count(vault))).toEqual({ origins: { 'sources/a.md': 1 }, gaps: [] });
    const both = naming([['x', 'sources/x']], { 'sources/x': 'x', 'sources/b/x': 'Other' });
    expect(brief(await count(both))).toEqual(whole);
  });

  it('may be the second one of a note, by its path, a heading or another line of it', async () => {
    const twice: Named[] = [
      ['Notice#Closure', 'sources/x'],
      ['Notice#Reasons', 'sources/x'],
      ['sources/x', 'sources/x'],
    ];
    expect(await answer(twice, { 'sources/x': 'Notice' })).toEqual(whole);
    const [one, two] = [lineIdOf('b', 0), lineIdOf('b', 1)];
    const vault = naming(
      [
        ['b', 'b', one],
        ['Report', 'b', two],
      ],
      { b: 'Report' },
      { b: [['sources/x'], ['sources/y']] },
    );
    expect(brief(await count(vault))).toEqual({
      origins: { 'sources/x.md': 1, 'sources/y.md': 1 },
      gaps: [],
    });
  });

  it('shows its place in the source, and none when it is not sure whose place it is', async () => {
    const placed = async (cited: Named[], titles: Record<string, string>, citing?: Citing) => {
      const vault = naming(cited, titles, citing);
      const { line } = lineOf(vault, 'a.md');
      line.sources = line.sources.map((s, i) => ({ ...s, at: `m${String(i)}` }));
      const { origins } = await count(vault);
      return origins.map((o): unknown => [o.key.split('\n').at(-1), o.paths[0]?.[1]?.at]).sort();
    };
    const visit: Named = ['Visit', 'sources/v'];
    const titles = { 'sources/x': 'Report', 'sources/v': 'Visit' };
    expect(await placed([['Report', 'sources/x'], visit], titles)).toEqual([
      ['sources/v.md', ['m1']],
      ['sources/x.md', ['m0']],
    ]);
    // Beside a note whose path is `Report`, that name could be of either.
    const beside: Named[] = [['Report', 'sources/x'], ['Report.md', 'Report'], visit];
    expect(await placed(beside, titles, { Report: ['sources/z'] })).toEqual([
      ['sources/v.md', []],
      ['sources/x.md', []],
      ['sources/z.md', []],
    ]);
  });

  it('is not certain of an endorsed line that two notes of a title hold', async () => {
    const vault = citingVault({ a: ['b'], b: ['sources/x'], c: ['sources/x'] });
    const id = lineIdOf('b');
    const { line } = lineOf(vault, 'a.md');
    line.pointers = [{ type: 'endorses', target: 'Report', line_id: id, resolved: true }];
    lineOf(vault, 'c.md').line.loc.line_id = id;
    for (const note of ['b.md', 'c.md']) {
      const read = vault.reads.get(note) ?? fail();
      read.text = read.text.replace(/^# ./, '# Report');
    }
    vault.edges.get(edgesKey('a.md', lineIdOf('a')))?.push({
      kind: 'relation',
      name: 'endorses',
      from: line.loc,
      to: lineOf(vault, 'b.md').line.loc,
      depth: 1,
    });
    expect((await count(vault)).gaps.map((g) => g.reason)).toContain('ambiguous');
  });

  it('means the file of one source before the title, though not the path, of another note', async () => {
    const titled = { 'sources/x': 'Monday', n: 'x' };
    expect(await answer([['x', 'sources/x']], titled)).toEqual(whole);
    // A `read` by the path never says which sources have the title.
    const beside = { 'sources/x': 'Monday', x: 'Other' };
    expect((await answer([['x', 'sources/x']], beside)).gaps).toEqual(['ambiguous a.md']);
    // Where no source has the name, the title comes first.
    const other = { 'team/x': 'x', 'old/x': 'Other' };
    expect(await answer([['x', 'team/x']], other, { 'team/x': ['sources/y'] })).toEqual({
      origins: { 'sources/y.md': 1 },
      gaps: [],
    });
  });

  it('does not hide behind another citation that accounts for the note', async () => {
    // [[Walk]] went to one of two sources of that title, [[Walk.md]] to the note itself.
    const found = await answer(
      [
        ['Walk', 'sources/x'],
        ['Walk.md', 'Walk'],
      ],
      { 'sources/x': 'Walk', 'sources/y': 'Walk' },
      { Walk: ['sources/z'] },
    );
    expect(found).toEqual({
      origins: { 'sources/x.md': 1, 'sources/z.md': 1 },
      gaps: ['ambiguous a.md'],
    });
  });

  /** Each origin by its note, with the places of every step of its first path. */
  const places = (found: OriginCount) =>
    Object.fromEntries(
      found.origins.map((o) => [isNote(o.loc) ? o.loc.note : '', o.paths[0]?.map((hop) => hop.at)]),
    );
  /** `a` cites as in `text`; each citation has its `@` place in the record as well. */
  const written = (vault: CitedVault, text: string) => {
    const { line } = lineOf(vault, 'a.md');
    (vault.reads.get('a.md') ?? fail()).text = `# a\n\n- [fact] a says so ${text}\n`;
    const cited = [...text.matchAll(/src:\[\[([^\]]+)\]\] @(\w+)/g)];
    line.sources = cited.map(([, target = '', at = '']) => ({ target, at, resolved: true }));
    return vault;
  };

  it('yields to a source of its title, though it is the path of another note cited too', async () => {
    // [[Round]] is a source of that title before it is the note Round.md, and two are.
    const vault = written(
      naming(
        [
          ['Round', 'sources/round-one'],
          ['Round.md', 'Round'],
          ['sources/round-one', 'sources/round-one'],
        ],
        { 'sources/round-one': 'Round', 'sources/round-two': 'Round' },
        { Round: ['sources/z'] },
      ),
      'src:[[Round]] @m1 src:[[Round.md]] @m2 src:[[sources/round-one]] @m3',
    );
    const found = await count(vault);
    expect(brief(found)).toEqual({
      origins: { 'sources/round-one.md': 1, 'sources/z.md': 1 },
      gaps: ['ambiguous a.md'],
    });
    expect(found.complete).toBe(false);
    // No place of a source is put on the path through Round.md, nor on any other.
    expect(places(found)).toEqual({
      'sources/round-one.md': [[], []],
      'sources/z.md': [[], [], []],
    });
  });

  it('yields to a source of its file name in the same way', async () => {
    const vault = written(
      naming(
        [
          ['x', 'sources/x'],
          ['x.md', 'x'],
          ['sources/x', 'sources/x'],
        ],
        { 'sources/x': 'Monday' },
        { x: ['sources/z'] },
      ),
      'src:[[x]] @m1 src:[[x.md]] @m2 src:[[sources/x]] @m3',
    );
    const found = await count(vault);
    expect(brief(found).gaps).toEqual(['ambiguous a.md']);
    expect(places(found)).toEqual({ 'sources/x.md': [[], []], 'sources/z.md': [[], [], []] });
  });

  it('is the path of a note beside a source, when no other name can mean that note', async () => {
    // Every link comes of a name, and the other name here is the path of the source.
    const beside = naming(
      [
        ['b', 'b'],
        ['sources/x', 'sources/x'],
      ],
      {},
      { b: ['sources/z'] },
    );
    const found = await count(written(beside, 'src:[[b]] @m1 src:[[sources/x]] @m2'));
    expect(found.complete).toBe(true);
    expect(places(found)).toEqual({
      'sources/x.md': [[], ['m2']],
      'sources/z.md': [[], ['m1'], []],
    });
    // Two headings of the note are one name of it.
    const headings = naming(
      [
        ['b#Closure', 'b'],
        ['b#Reasons', 'b'],
        ['sources/x', 'sources/x'],
      ],
      {},
      { b: ['sources/z'] },
    );
    const twice = await count(
      written(headings, 'src:[[b#Closure]] @m1 src:[[b#Reasons]] @m2 src:[[sources/x]] @m3'),
    );
    expect(twice.complete).toBe(true);
    expect(places(twice)['sources/z.md']).toEqual([[], ['m1', 'm2'], []]);
  });

  /** A note of `lines` lines of prose, with `last` after them. */
  const long = (vault: CitedVault, note: string, last: string, lines = 60) => {
    const read = vault.reads.get(note) ?? fail();
    read.text = `${Array.from({ length: lines }, (_, i) => `Line ${String(i + 1)}.`).join('\n')}\n${last}\n`;
  };

  it('is not certain by a file name of two sources, where the title of one is past the lines read', async () => {
    // `read` finds the note titled X for [[x]]. A link does not: it goes by the file name.
    const vault = naming([['x', 'sources/x']], { 'sources/z/x': 'Tuesday' });
    long(vault, 'sources/x.md', '# X');
    const client = citedClient(vault);
    expect(brief(await trace(client, vault, 'a.md'))).toEqual(unsure);
    // The title was asked for in its first lines, and then the file name looked up.
    const asked = client.asked.map(({ tool, args }) => [
      tool,
      (args as { max_lines?: number } | undefined)?.max_lines,
    ]);
    expect(asked).toContainEqual(['read', 50]);
    expect(asked.map(([tool]) => tool)).toContain('search');
  });

  it('is not certain either where the frontmatter does not end in the lines read', async () => {
    const vault = naming([['x', 'sources/x']], { 'sources/z/x': 'Tuesday' });
    const keys = Array.from({ length: 55 }, (_, i) => `k${String(i)}: v`);
    // A comment of the frontmatter is no heading, and the title comes after it.
    (vault.reads.get('sources/x.md') ?? fail()).text = [
      '---',
      '# x',
      ...keys,
      'title: X',
      '---',
      'Words.',
      '',
    ].join('\n');
    expect(brief(await count(vault))).toEqual(unsure);
  });

  it('is certain of a long source by its file name or title, where both come to that source', async () => {
    // No heading at all: the file name is the title, and no other file has it.
    const named = naming([['x', 'sources/x']], { n: 'Other' });
    long(named, 'sources/x.md', 'The end.');
    expect(brief(await count(named))).toEqual(whole);
    // A title past the lines read, and no file of that name: a link goes by the title.
    const titled = naming([['Notice', 'sources/x']]);
    long(titled, 'sources/x.md', '# Notice');
    expect(brief(await count(titled))).toEqual(whole);
  });

  it('is not looked up by a file name where a title past the lines read may be the same', async () => {
    // sources/n.md is titled `x` in its last line, which a citation takes before a file name.
    const vault = written(
      naming([
        ['x', 'sources/n'],
        ['sources/n', 'sources/n'],
        ['sources/x', 'sources/x'],
      ]),
      'src:[[x]] @m1 src:[[sources/n]] @m2 src:[[sources/x]] @m3',
    );
    long(vault, 'sources/n.md', '# x');
    const found = await count(vault);
    expect(brief(found)).toEqual({
      origins: { 'sources/n.md': 1, 'sources/x.md': 1 },
      gaps: ['lookup a.md'],
    });
    expect(places(found)).toEqual({ 'sources/n.md': [[], []], 'sources/x.md': [[], []] });
  });

  it('is not the note of a title past the lines read where the name may go by what is before its `#`', async () => {
    // sources/y.md is titled `notice#closure` in its last line, so the link goes to Notice.
    const vault = written(
      naming(
        [
          ['Notice#Closure', 'sources/x'],
          ['sources/y', 'sources/y'],
          ['sources/x', 'sources/x'],
        ],
        { 'sources/x': 'Notice' },
      ),
      'src:[[Notice#Closure]] @m1 src:[[sources/y]] @m2 src:[[sources/x]] @m3',
    );
    long(vault, 'sources/y.md', '# notice#closure');
    const found = await count(vault);
    expect(brief(found).gaps).toEqual(['lookup a.md']);
    expect(places(found)).toEqual({ 'sources/x.md': [[], []], 'sources/y.md': [[], []] });
  });

  it('goes by what is before the `#` when only a title in another case has the whole of it', async () => {
    // `read` finds the note titled `notice#closure`, which no link does.
    for (const other of ['sources/y', 'n']) {
      const titles = { 'sources/x': 'Notice', [other]: 'notice#closure' };
      const found = await count(naming([['Notice#Closure', 'sources/x']], titles));
      expect(brief(found), other).toEqual(whole);
      expect(found.complete, other).toBe(true);
    }
  });

  it('is no more certain by the id of a line that both notes hold', async () => {
    const id = lineIdOf('b');
    const vault = naming(
      [['Report', 'b', id]],
      { b: 'Report', c: 'Report' },
      { b: ['sources/x'], c: ['sources/x'] },
    );
    lineOf(vault, 'c.md').line.loc.line_id = id;
    expect(brief(await count(vault))).toEqual(unsure);
  });

  it('is not said to be unreadable when only looking it up failed', async () => {
    const vault = naming([['Notice', 'sources/x']], { 'sources/x': 'Notice' });
    const before = ({ tool, note }: { tool: string; note?: string | undefined }) => {
      if (tool === 'read' && note === 'Notice') throw new ApiError(404, 'not_found', 'gone');
    };
    const found = await trace(citedClient(vault, { before }), vault, 'a.md');
    expect(brief(found)).toEqual({ ...unsure, gaps: ['lookup a.md'] });
  });

  it('ends the trace when the server is lost, or the vault closed, as it is looked up', async () => {
    const vault = naming(
      [
        ['sources/x', 'sources/x'],
        ['b', 'b'],
      ],
      { 'sources/x': 'Notice' },
      { b: ['sources/x'] },
    );
    // By now the source was read, so nothing but the lookup would notice.
    lineOf(vault, 'b.md').line.sources = [{ target: 'Notice', resolved: true }];
    const failing = (error: ApiError) => ({
      before: ({ tool, note }: { tool: string; note?: string | undefined }) => {
        if (tool !== 'session' && (tool === 'search' || note === 'Notice')) throw error;
      },
      vaults: [],
    });
    const lost = new ApiError(503, 'internal', 'busy');
    await expect(trace(citedClient(vault, failing(lost)), vault, 'a.md')).rejects.toBe(lost);
    const gone = new ApiError(404, 'not_found', 'gone');
    await expect(trace(citedClient(vault, failing(gone)), vault, 'a.md')).rejects.toBeInstanceOf(
      AccessEnded,
    );
  });
});

describe('the line the trace starts at', () => {
  it('is the same line when its note gained another since it was shown', async () => {
    const vault = citingVault({ a: ['sources/x'] });
    const { line, raw } = lineOf(vault, 'a.md');
    const shown = { ...line, loc: { ...line.loc, checksum: 'sha256:before' } };
    const { signal } = new AbortController();
    const found = await traceOrigins(citedClient(vault), shown, raw, signal);
    expect(brief(found)).toEqual({ origins: { 'sources/x.md': 1 }, gaps: [] });
  });

  it('is read again when what it cites was not there yet as it was shown', async () => {
    const vault = citingVault({ a: ['sources/x'] });
    const { line, raw } = lineOf(vault, 'a.md');
    const shown = { ...line, sources: [{ target: 'sources/x', resolved: false }] };
    const { signal } = new AbortController();
    const found = await traceOrigins(citedClient(vault), shown, raw, signal);
    expect(brief(found)).toEqual({ origins: { 'sources/x.md': 1 }, gaps: [] });
  });

  it('is not whole when the server shortened it', async () => {
    const vault = citingVault({ a: ['sources/x'] });
    const { line } = lineOf(vault, 'a.md');
    line.author = { ...line.author, cut: true };
    expect(brief(await count(vault))).toEqual({
      origins: { 'sources/x.md': 1 },
      gaps: ['cut a.md'],
    });
    // Nor is it said to cite nothing, when the rest may do so.
    line.sources = [];
    vault.edges.set(edgesKey('a.md', lineIdOf('a')), []);
    expect(brief(await count(vault)).gaps).toEqual(['cut a.md']);
  });

  it('is apart from the same line in another note, which it may cite', async () => {
    const vault = citingVault({ a: ['b'], b: ['sources/x'] });
    const id = lineIdOf('a');
    const { line } = lineOf(vault, 'b.md');
    const edges = vault.edges.get(edgesKey('b.md', lineIdOf('b'))) ?? fail();
    line.loc.line_id = id;
    vault.edges.set(
      edgesKey('b.md', id),
      edges.map((e) => ({ ...e, from: line.loc })),
    );
    expect(brief(await count(vault))).toEqual({ origins: { 'sources/x.md': 1 }, gaps: [] });
  });
});

describe('the limits of one trace', () => {
  it('goes eight steps from the line and no further', async () => {
    const chain = (steps: number) =>
      citingVault(
        Object.fromEntries(
          Array.from({ length: steps }, (_, i) => [
            i === 0 ? 'a' : `n${String(i)}`,
            [i === steps - 1 ? 'sources/x' : `n${String(i + 1)}`],
          ]),
        ),
      );
    expect(brief(await count(chain(8)))).toEqual({ origins: { 'sources/x.md': 1 }, gaps: [] });
    const vault = chain(9);
    const client = citedClient(vault);
    expect(brief(await trace(client, vault, 'a.md'))).toEqual({
      origins: {},
      gaps: ['depth sources/x.md'],
    });
    expect(client.asked.some(({ note }) => note === 'sources/x.md')).toBe(false);
  });

  it('asks for nothing that is cited past the last step, not even what a name means', async () => {
    const nine = Array.from({ length: 9 }, (_, i) => [`n${String(i)}`, [`n${String(i + 1)}`]]);
    const vault = citingVault(Object.fromEntries(nine) as Citing);
    lineOf(vault, 'n8.md').line.sources = [{ target: 'Far', resolved: true }];
    const client = citedClient(vault);
    const found = await trace(client, vault, 'n0.md');
    expect(found.gaps.map((g) => g.reason)).toEqual(['depth']);
    expect(client.asked.map(({ note }) => note)).not.toContain('Far');
    expect(client.asked.map(({ note }) => note)).not.toContain('n9.md');
    // A citation with no link at all is missed there as elsewhere.
    vault.edges.set(edgesKey('n8.md', lineIdOf('n8')), []);
    expect(brief(await count(vault, 'n0.md')).gaps).toEqual(['mismatch n8.md']);
  });

  it(`makes at most ${String(MAX_CALLS)} requests, and counts what they found`, async () => {
    const vault = citingVault({
      a: Array.from({ length: 82 }, (_, i) => `sources/s${String(i).padStart(2, '0')}`),
    });
    const client = citedClient(vault);
    const found = await trace(client, vault, 'a.md');
    // Two pages of links and the line, then one read for each source. Who may read is
    // asked besides.
    expect(client.asked).toHaveLength(MAX_CALLS + 1);
    expect(found.origins).toHaveLength(MAX_CALLS - 3);
    expect(found.gaps.map((g) => g.reason)).toEqual(Array(21).fill('calls'));
  });

  it('reads four pages of links for a line', async () => {
    const vault = citingVault({ a: [] });
    const { line } = lineOf(vault, 'a.md');
    const drift: Drift = { anchor: '', line: 3, drift: 'none', basis: 'blob' };
    for (let i = 0; i < 201; i += 1) {
      const anchor = { ...drift, anchor: `code://r/x.rs#L${String(i + 1)}@${'a'.repeat(40)}` };
      line.anchors.push(anchor);
      vault.edges.get(edgesKey('a.md', lineIdOf('a')))?.push({
        kind: 'anchor',
        from: line.loc,
        to: { repo: 'r', path: 'x.rs', commit: 'a'.repeat(40), lines: [i + 1, i + 1] },
        depth: 1,
        drift: anchor,
      });
    }
    const client = citedClient(vault);
    const found = await trace(client, vault, 'a.md');
    expect(client.asked.filter(({ tool }) => tool === 'links')).toHaveLength(4);
    expect(found.origins).toHaveLength(1);
    expect(found.gaps.map((g) => g.reason).sort()).toEqual(['pages', 'visits']);
  });

  it('stops where paths multiply, reading each note once', async () => {
    const layer = (n: number) => ['p', 'q', 'r'].map((x) => `${x}${String(n)}`);
    const vault = citingVault({
      a: layer(1),
      ...Object.fromEntries(
        [1, 2, 3, 4, 5].flatMap((n) =>
          layer(n).map((name) => [name, n === 5 ? ['sources/x'] : layer(n + 1)]),
        ),
      ),
    });
    const client = citedClient(vault);
    const found = await trace(client, vault, 'a.md');
    expect(client.asked).toHaveLength(2 + 15 * 2 + 1 + 1);
    expect(found.gaps.map((g) => g.reason)).toEqual(['visits']);
  });
});

describe('a trace that cannot go on', () => {
  const vault = citingVault({ a: ['b', 'sources/x'], b: ['sources/x'] });
  const at = (tool: CitedCall['tool'], note: string, error: Error) => (call: CitedCall) => {
    if (call.tool === tool && call.note === note) throw error;
  };
  const gone = new ApiError(404, 'not_found', 'no note "b.md" in vault "org"');

  it('shows nothing of a vault that closed on the way', async () => {
    const client = citedClient(vault, {
      before: at('read', 'sources/x.md', gone),
      vaults: ['eng'],
    });
    await expect(trace(client, vault, 'a.md')).rejects.toBeInstanceOf(AccessEnded);
    expect(client.asked.at(-1)?.tool).toBe('session');
  });

  it('says the same when the line itself is the first thing not found', async () => {
    const before = at('links', 'a.md', gone);
    const closed = citedClient(vault, { before, vaults: ['eng'] });
    await expect(trace(closed, vault, 'a.md')).rejects.toBeInstanceOf(AccessEnded);
    await expect(trace(citedClient(vault, { before }), vault, 'a.md')).rejects.toBe(gone);
  });

  it('asks last of all who may read, also when nothing was missing', async () => {
    const lost = citedClient(vault, { before: at('read', 'b.md', gone) });
    expect(brief(await trace(lost, vault, 'a.md')).gaps).toEqual(['unread b.md']);
    expect(lost.asked.map(({ tool }) => tool).indexOf('session')).toBe(lost.asked.length - 1);
    const closed = citedClient(vault, { vaults: ['eng'] });
    await expect(trace(closed, vault, 'a.md')).rejects.toBeInstanceOf(AccessEnded);
  });

  it('shows nothing of a closed vault when the last request went to a name', async () => {
    const many = citingVault({
      a: Array.from({ length: 62 }, (_, i) => `sources/s${String(i).padStart(2, '0')}`),
    });
    const { line } = lineOf(many, 'a.md');
    const last = line.sources.at(-1) ?? fail();
    last.target = 'Last#Heading';
    const client = citedClient(many, { vaults: ['eng'], before: at('read', 'Last#Heading', gone) });
    await expect(trace(client, many, 'a.md')).rejects.toBeInstanceOf(AccessEnded);
  });

  it.each([
    new ApiError(429, 'refused', 'slow down', undefined, undefined, 5),
    new ApiError(503, 'internal', 'busy'),
    new ApiError(401, 'refused', 'unauthorized'),
    new ApiError(0, 'network', 'no answer'),
  ])('fails as a whole on $status $code, and asks no more', async (error) => {
    const client = citedClient(vault, { before: at('read', 'b.md', error) });
    await expect(trace(client, vault, 'a.md')).rejects.toBe(error);
    expect(client.asked.at(-1)?.note).toBe('b.md');
  });

  it('fails when the line’s own links cannot be read, and leaves a gap for another’s', async () => {
    const error = new ApiError(500, 'internal', 'disk');
    const own = citedClient(vault, { before: at('links', 'a.md', error) });
    await expect(trace(own, vault, 'a.md')).rejects.toBe(error);
    const other = citedClient(vault, { before: at('links', 'b.md', error) });
    expect(brief(await trace(other, vault, 'a.md'))).toEqual({
      origins: { 'sources/x.md': 1 },
      gaps: ['failed b.md'],
    });
    const moved = new ApiError(409, 'cursor_expired', 'moved');
    const expired = citedClient(vault, { before: at('links', 'b.md', moved) });
    expect(brief(await trace(expired, vault, 'a.md')).gaps).toEqual(['changed b.md']);
  });

  it('asks nothing more once cancelled, whatever the call in flight answers', async () => {
    const controller = new AbortController();
    const client = citedClient(vault, {
      before: ({ note }) => {
        if (note === 'b.md') controller.abort();
      },
    });
    const { line, raw } = lineOf(vault, 'a.md');
    await expect(traceOrigins(client, line, raw, controller.signal)).rejects.toThrow(/abort/i);
    expect(client.asked.map(({ note }) => note)).toEqual(['a.md', 'a.md', 'b.md']);
    expect(client.asked.every(({ signal }) => signal === controller.signal)).toBe(true);
  });

  it('gives no answer when cancelled during its last request', async () => {
    const controller = new AbortController();
    const client = citedClient(vault, {
      before: ({ note }) => {
        if (note === 'sources/x.md') controller.abort();
      },
    });
    const { line, raw } = lineOf(vault, 'a.md');
    await expect(traceOrigins(client, line, raw, controller.signal)).rejects.toThrow(/abort/i);
  });
});
