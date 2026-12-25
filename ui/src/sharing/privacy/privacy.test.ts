import { assert, describe, expect, it } from 'vitest';

import type { GraphEdge, GraphNote } from '../../atlas/types';
import { buildGraphExport, type ExportRequest } from './index';

const hidden = 'team/canary-hidden';
const readable = 'team/canary-visible';

function notes(count: number, vault = readable) {
  return Array.from({ length: count }, (_, i) => {
    const note: GraphNote = {
      vault,
      path: `canary-folder/canary-file-${i}.md`,
      title: `Canary label ${i}`,
      lines: 1,
      valid_lines: 1,
      cites: true,
      anchored: true,
      prov: { stated: 1, inferred: 0, hunch: 0, none: 0 },
      kinds: { human: 1, ai: 0 },
      categories: ['canary-category'],
      drifted: 0,
      superseded: 0,
    };
    return {
      note,
      visible: true,
      selected: true,
      id: `canary-node-${i}`,
      x: 137.12345 + i,
      y: -932.54321,
      author: 'canary-author',
      prompt: 'canary-prompt',
      url: 'https://canary.invalid/private',
      timestamp: '2025-07-21T14:17:26Z',
    };
  });
}

function at<T>(rows: T[], i: number) {
  const row = rows[i];
  assert.isDefined(row);
  return row;
}

function request(count: number, shape: 'star' | 'chain' = 'star') {
  const selection = notes(count);
  const edges: GraphEdge[] = selection.slice(1).map(({ note }, i) => ({
    kind: 'relation',
    name: i === 0 ? 'canary-unique' : 'canary-common',
    from: { vault: readable, note: at(selection, shape === 'star' ? 0 : i).note.path },
    to: { vault: readable, note: note.path },
  }));
  const input = {
    confirmed: true,
    viewer: {
      status: 'ready',
      session: {
        api: 1,
        mode: 'hosted',
        server: { name: 'exograph', version: 'canary-version' },
        caller: { actor: 'person:canary', chain: ['person:canary'], identity_trust: 'credential' },
        vaults: { read: [readable, 'org'], write: [hidden] },
        tools: [],
      },
    },
    selection,
  } satisfies ExportRequest;
  return {
    ...input,
    edges,
    metadata: { title: 'canary-title' },
    filename: 'canary-download.json',
    summary: 'canary-description',
  };
}

describe('graph export boundary', () => {
  it('serializes only the public template, including the filename and accessible text', () => {
    const input = request(17);
    const result = buildGraphExport(input);
    expect(result).toStrictEqual({
      filename: 'graph-summary.json',
      band: '10–49',
      illustration: 'ring',
      marks: 6,
      summary: '10–49 selected notes after suppression. Illustrative ring with synthetic links.',
      warning: 'Size and changes between exports can still identify a project.',
    });
    const bytes = JSON.stringify(result);
    expect(bytes).not.toMatch(/canary|137\.12345|-932\.54321|2025-07-21|https:|\.md/i);
    expect(Object.isFrozen(result)).toBe(true);
  });

  it('erases the hub, rare relation, order, identities, positions and exact size', () => {
    const star = request(17);
    const chain = request(17, 'chain');
    expect(star.edges).not.toEqual(chain.edges);
    const bytes = JSON.stringify(buildGraphExport(star));
    expect(JSON.stringify(buildGraphExport(chain))).toBe(bytes);
    chain.selection.reverse();
    for (const row of chain.selection) {
      row.note.path = `other/${row.id}.md`;
      row.x = 0;
    }
    expect(JSON.stringify(buildGraphExport(chain))).toBe(bytes);
    expect(JSON.stringify(buildGraphExport(request(49)))).toBe(bytes);
  });

  it.each([0, 9, 10, 49, 50, 199, 200])(
    'removing inaccessible, filtered and unselected notes preserves every byte at %i',
    (count) => {
      const clean = request(count);
      const mixed = request(count);
      const filtered = notes(201, 'org').map((row) => ({ ...row, visible: false }));
      const unselected = notes(201, 'org').map((row) => ({ ...row, selected: false }));
      at(filtered, 0).note.cut = true;
      at(unselected, 0).note.cut = true;
      Reflect.deleteProperty(at(filtered, 1), 'selected');
      Reflect.deleteProperty(at(unselected, 1), 'visible');
      mixed.selection.unshift(...notes(201, hidden), ...filtered, ...unselected);
      mixed.edges.push({
        kind: 'citation',
        from: { vault: readable, note: 'canary-folder/canary-file-0.md' },
        to: { vault: hidden, note: 'canary-private.md' },
      });
      expect(JSON.stringify(buildGraphExport(mixed))).toBe(JSON.stringify(buildGraphExport(clean)));
    },
  );

  it('never inspects private contents, even when a hidden note was cut', () => {
    const input = request(10);
    const before = JSON.stringify(buildGraphExport(input));
    const denied = at(notes(1, hidden), 0);
    denied.note.cut = true;
    const unreadable = () => {
      throw new Error('canary-exception');
    };
    Object.defineProperty(denied.note, 'path', { get: unreadable });
    Object.defineProperty(denied, 'selected', { get: unreadable });
    input.selection.unshift(denied);
    Object.defineProperty(input, 'edges', { get: unreadable });
    expect(JSON.stringify(buildGraphExport(input))).toBe(before);
  });

  it('suppresses small vault groups before pooling distinct notes', () => {
    const input = request(9);
    input.selection.push(...notes(9), ...notes(9, 'org'));
    expect(buildGraphExport(input)).toBeNull();
    const large = request(49);
    large.selection.push(...notes(9, 'org'));
    expect(buildGraphExport(large)?.band).toBe('10–49');
    large.selection.push(...notes(10, 'org'));
    expect(buildGraphExport(large)?.band).toBe('50–199');
  });

  it.each([
    [10, '10–49', 6],
    [50, '50–199', 8],
    [199, '50–199', 8],
    [200, '200+', 12],
  ] as const)('chooses one fixed illustration for %i notes', (count, band, marks) => {
    expect(buildGraphExport(request(count))).toMatchObject({ band, marks, illustration: 'ring' });
  });

  it('requires a current, confirmed selection and unambiguous read access', () => {
    const input = request(10);
    expect(buildGraphExport({ ...input, confirmed: false })).toBeNull();
    expect(buildGraphExport({ ...input, viewer: { status: 'loading' } })).toBeNull();
    input.viewer.session.vaults.read = ['org'];
    expect(buildGraphExport(input)).toBeNull();
    const { session } = request(10).viewer;
    for (const incomplete of [
      { ...session, cut: true },
      { ...session, vaults: { ...session.vaults, cut: true } },
      { ...session, caller: { ...session.caller, cut: true } },
    ] as const) {
      expect(
        buildGraphExport({ ...input, viewer: { status: 'ready', session: incomplete } }),
      ).toBeNull();
    }
  });

  it('rejects malformed read grants and unknown session versions', () => {
    for (const read of [readable, new Set([readable]), [readable, 'team/../canary']]) {
      const input = request(10);
      Object.assign(input.viewer.session.vaults, { read });
      expect(buildGraphExport(input)).toBeNull();
    }
    const input = request(10);
    Object.assign(input.viewer.session, { api: 2 });
    expect(buildGraphExport(input)).toBeNull();
  });

  it.each(['confirmed', 'selected', 'visible', 'vault', 'path', 'read'] as const)(
    'rejects inherited %s',
    (key) => {
      const input = request(10);
      const row = at(input.selection, 0);
      const records = {
        confirmed: input,
        selected: row,
        visible: row,
        vault: row.note,
        path: row.note,
        read: input.viewer.session.vaults,
      };
      const record = records[key];
      Object.setPrototypeOf(record, { ...record });
      Reflect.deleteProperty(record, key);
      expect(buildGraphExport(input)).toBeNull();
    },
  );

  it('fails closed on malformed data and never relays a private exception', () => {
    const input = request(10);
    for (const patch of [{ confirmed: 'yes' }, { selection: null }, { viewer: null }]) {
      const malformed = request(10);
      Object.assign(malformed, patch);
      expect(buildGraphExport(malformed)).toBeNull();
    }
    for (const patch of [{ selected: 1 }, { visible: 'true' }, { visible: undefined }]) {
      const malformed = request(11);
      Object.assign(at(malformed.selection, 0), patch);
      expect(buildGraphExport(malformed)).toBeNull();
    }
    for (const patch of [
      { cut: true },
      { path: '' },
      { path: '../canary.md' },
      { path: 'sources/canary.md' },
      { path: 'folder\\canary.md' },
      { path: 'canary\0.md' },
    ]) {
      const malformed = request(11);
      Object.assign(at(malformed.selection, 0).note, patch);
      expect(buildGraphExport(malformed)).toBeNull();
    }
    Object.defineProperty(at(input.selection, 0).note, 'path', {
      get() {
        throw new Error('canary-exception');
      },
    });
    expect(buildGraphExport(input)).toBeNull();
  });
});
