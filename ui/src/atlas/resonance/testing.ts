// A made-up memory for the tests and the example: notes in, the answers `read` and `links`
// would give out. Nothing here comes from a real vault, and no view imports it.

import type {
  Author,
  Drift,
  Link,
  NoteLoc,
  ObsLine,
  Provenance,
  ReadResult,
} from '../../api/generated';
import type { LineId, ResonanceInput } from './classify';

export const VAULT = 'team/garden';
export const COMMIT = 'c0de'.repeat(10);

export interface Observation {
  id: string;
  says: string;
  by?: string;
  written?: string;
  provenance?: Provenance;
  /** Notes it cites as `src`, by path. */
  src?: readonly string[];
  /** Code it is anchored to: `path` or `path@commit`; `!` before it: not mirrored. */
  code?: readonly string[];
  endorses?: string;
  contradicts?: string;
  /** The id of the line that replaces it, and the day that starts. */
  replaced?: { by: string; on: string };
  /** Sources as its writer was served them: path to version. */
  served?: Readonly<Record<string, string>>;
}

/** A source is its text's version, a derived note its observations. */
export type Memory = Readonly<Record<string, string | readonly Observation[]>>;

function hash(text: string): string {
  let h = 0x811c9dc5;
  for (const char of text) h = Math.imul(h ^ (char.codePointAt(0) ?? 0), 0x01000193) >>> 0;
  return `sha256:${h.toString(16).padStart(8, '0').repeat(8)}`;
}

function author(name: string): Author {
  const human = name.startsWith('person:');
  return {
    id: hash(name).slice(7, 15),
    kind: human ? 'human' : 'ai',
    actor: name,
    chain: [name],
    owners: {},
    identity_trust: 'local',
    origin: 'record',
  };
}

const titleOf = (path: string) => (path.split('/').pop() ?? path).replace(/\.md$/, '');

/**
 * The answers a reader gets. A note in `hidden` is left out of all of them, as the server
 * leaves out what the reader may not see: a citation of it is `resolved: false`.
 */
export function answers(
  memory: Memory,
  hidden: readonly string[] = [],
): Pick<ResonanceInput, 'reads' | 'links'> {
  const visible = Object.entries(memory).filter(([path]) => !hidden.includes(path));
  const sums = new Map(visible.map(([path, body]) => [path, hash(JSON.stringify(body))]));
  const places = new Map<string, NoteLoc>();
  for (const [path, body] of visible) {
    if (typeof body === 'string') continue;
    for (const [i, { id }] of body.entries()) {
      places.set(id, {
        vault: VAULT,
        note: path,
        checksum: sums.get(path) ?? '',
        lines: [i + 3, i + 3],
        line_id: id,
      });
    }
  }
  const links: Link[] = [];
  const reads = visible.flatMap(([path, body]): ReadResult[] => {
    if (typeof body === 'string') return [];
    const raws: string[] = [];
    const lines = body.map((o): ObsLine => {
      const from = places.get(o.id) as NoteLoc;
      const day = o.written ?? '2026-11-02';
      const by = o.by ?? 'person:ada';
      const provenance = o.provenance === undefined ? 'stated' : o.provenance;
      const relate = (name: string, to: NoteLoc | undefined) => {
        if (to) links.push({ kind: 'relation', name, from, to, depth: 1 });
      };
      for (const target of o.src ?? []) {
        const checksum = sums.get(target);
        relate('src', checksum ? { vault: VAULT, note: target, checksum } : undefined);
      }
      const pointers: ObsLine['pointers'] = [];
      for (const type of ['endorses', 'contradicts'] as const) {
        const id = o[type];
        if (id === undefined) continue;
        const to = places.get(id);
        relate(type, to);
        pointers.push({
          type,
          target: to ? titleOf(to.note) : 'Elsewhere',
          line_id: id,
          resolved: to !== undefined,
        });
      }
      const anchors = (o.code ?? []).map((spec): Drift => {
        const missing = spec.startsWith('!');
        const [file = '', commit = COMMIT] = spec.replace('!', '').split('@');
        const drift: Drift = {
          anchor: `code://example.test/garden/${file}@${commit}`,
          line: from.lines?.[0] ?? 1,
          drift: missing ? 'unresolved' : commit === COMMIT ? 'none' : 'changed',
          basis: 'blob',
        };
        const repo = 'example.test/garden';
        links.push({
          kind: 'anchor',
          from,
          to: missing ? { repo } : { repo, path: file, commit },
          depth: 1,
          drift,
        });
        return drift;
      });
      for (const [target, version] of Object.entries(o.served ?? {})) {
        const to = { vault: VAULT, note: target, checksum: hash(JSON.stringify(version)) };
        if (sums.has(target)) links.push({ kind: 'evidence', from, to, depth: 1 });
      }
      const category = o.contradicts ? 'contradiction' : o.endorses ? 'endorsed' : 'fact';
      const cites = (o.src ?? []).map((target) => ` src:[[${titleOf(target)}]]`).join('');
      const tag = provenance ? ` #${provenance}` : '';
      raws.push(
        `- [${category}] ${o.says}${tag} (by:${by.replace(/^\w+:/, '')} ${day})${cites} (${day})`,
      );
      return {
        loc: from,
        category,
        provenance,
        author: author(by),
        written: day,
        date: day,
        valid: { from: day, ...(o.replaced ? { to: o.replaced.on } : {}) },
        sources: (o.src ?? []).map((target) => ({
          target: titleOf(target),
          resolved: sums.has(target),
        })),
        pointers,
        anchors,
        ...(o.replaced ? { superseded_by: [places.get(o.replaced.by) ?? from] } : {}),
      };
    });
    return [
      {
        loc: { vault: VAULT, note: path, checksum: sums.get(path) ?? '' },
        text: [`# ${titleOf(path)}`, '', ...raws, ''].join('\n'),
        truncated: false,
        lines,
      },
    ];
  });
  return { reads, links };
}

// ---- the greenhouse pump ----

export const CLAIM: LineId = { vault: VAULT, note: 'pump.md', line_id: 'c1a100000001' };

export const CLAIM_LINE: Observation = {
  id: CLAIM.line_id,
  says: 'The greenhouse pump stops below 5 °C.',
  by: 'agent:planner',
  provenance: 'inferred',
  written: '2026-11-02',
  src: ['sources/pump-log.md'],
};

/** One source, and two agents that pass it on. */
export const COPIED: Memory = {
  'sources/pump-log.md': 'Pump log, first copy',
  'pump.md': [CLAIM_LINE],
  'digest.md': [
    {
      id: 'd19e57000001',
      says: 'The pump stopped in the cold.',
      by: 'agent:digest',
      written: '2026-11-03',
      src: ['sources/pump-log.md'],
      endorses: CLAIM.line_id,
    },
  ],
  'scout.md': [
    {
      id: '5c0070000001',
      says: 'Confirmed by the digest.',
      by: 'agent:scout',
      written: '2026-11-04',
      src: ['digest.md'],
      endorses: CLAIM.line_id,
    },
  ],
};

export const VISIT: Observation = {
  id: '715170000001',
  says: 'Priya watched the pump stop at 4 °C.',
  by: 'person:priya',
  written: '2026-11-05',
  src: ['sources/night-visit.md'],
  endorses: CLAIM.line_id,
};

/** The same, and a visit that saw it apart from the log. */
export const REINFORCED: Memory = {
  ...COPIED,
  'sources/night-visit.md': 'Priya stood by the pump at 4 °C',
  'visit.md': [VISIT],
};

/** Every way a line can react, around the reinforced claim. */
export const DISPUTED: Memory = {
  ...REINFORCED,
  'sources/bench-test.md': 'Bench test at 3 °C',
  'review.md': [
    {
      id: 'a9ee00000001',
      says: 'I agree with this.',
      by: 'person:ben',
      written: '2026-11-06',
      endorses: CLAIM.line_id,
    },
    {
      id: 'd15a00000001',
      says: 'It ran at 3 °C on the bench.',
      by: 'person:kim',
      written: '2026-11-07',
      src: ['sources/bench-test.md'],
      contradicts: CLAIM.line_id,
    },
    {
      id: '5ee400000001',
      says: 'Someone said the same in the shop.',
      by: 'agent:scout',
      written: '2026-11-08',
      src: ['hearsay.md'],
      endorses: CLAIM.line_id,
    },
    {
      id: '01d000000001',
      says: 'The thermostat log shows it too.',
      by: 'agent:digest',
      written: '2026-11-07',
      src: ['sources/thermostat.md'],
      endorses: CLAIM.line_id,
      replaced: { by: '5ee400000001', on: '2026-11-08' },
    },
  ],
  'sources/thermostat.md': 'Thermostat log',
  'hearsay.md': [{ id: '4ea000000001', says: 'The pump hates the cold.', src: ['echo.md'] }],
  'echo.md': [{ id: 'ec4000000001', says: 'The pump hates cold.', src: ['hearsay.md'] }],
};

/** `count` agents that each write down the same source again. */
export function burst(memory: Memory, source: string, count: number): Memory {
  const copies = Array.from({ length: count }, (_, i): [string, readonly Observation[]] => {
    const n = String(i).padStart(4, '0');
    return [
      `copies/${n}.md`,
      [
        {
          id: `b0057000${n}`,
          says: `Copy ${i + 1}: the pump stopped in the cold.`,
          by: `agent:copy-${i + 1}`,
          written: '2026-11-10',
          src: [source],
          endorses: CLAIM.line_id,
        },
      ],
    ];
  });
  return { ...memory, ...Object.fromEntries(copies) };
}
