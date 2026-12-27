// The public eval/writers convention. A report is a quote, never proof of a run.
// Only read the two fixed source paths in the write's own vault.
import { ApiError, type ApiClient } from '../../api/client';
import type { ActivityWrite } from '../../api/generated';
import { inTurn } from '../../briefing/load';
import { textPlace } from '../../provenance/model';
import type { WriteChange } from '../window';
import type { Replaced } from './replaced';

interface Report {
  claim: string;
  report: string;
  result: string;
  run?: string;
  copy_of?: string;
}

interface Receipt {
  claim: string;
  run: string;
  result: string;
  test: string;
  fixtures: string[];
  assumptions: string[];
  conditions?: string[];
  unit?: string;
}

const label = (value: unknown) =>
  typeof value === 'string' && value !== '' && value.trim() === value;
const receiptFields = [
  'claim',
  'run',
  'test',
  'result',
  'fixtures',
  'assumptions',
  'conditions',
  'unit',
];

function record(text: string): Record<string, unknown> | undefined {
  try {
    const row: unknown = JSON.parse(text);
    // The writers quote compact JSON. A round trip also rejects duplicate keys.
    if (row && typeof row === 'object' && !Array.isArray(row) && JSON.stringify(row) === text)
      return row as Record<string, unknown>;
  } catch {
    // Other observations are ordinary changes.
  }
}

function report(text: string) {
  const row = record(text);
  if (
    row &&
    label(row.claim) &&
    label(row.report) &&
    label(row.result) &&
    !('run' in row && 'copy_of' in row) &&
    Object.keys(row).every(
      (k) =>
        ['claim', 'report', 'result', 'run', 'copy_of', 'model', 'text'].includes(k) &&
        label(row[k]),
    )
  )
    return row as unknown as Report;
}

function receipt(text: string) {
  const row = record(text);
  if (
    !row ||
    !label(row.claim) ||
    !label(row.run) ||
    !label(row.result) ||
    !label(row.test) ||
    ('unit' in row && !label(row.unit)) ||
    Object.keys(row).some((key) => !receiptFields.includes(key))
  )
    return;
  for (const key of ['fixtures', 'assumptions', 'conditions']) {
    if (key === 'conditions' && !(key in row)) continue;
    const items = row[key];
    if (!Array.isArray(items) || !items.every(label)) return;
    row[key] = [...new Set(items)].sort();
  }
  return row as unknown as Receipt;
}

export function reportsIn(
  writes: WriteChange[],
  rowOf: (write: WriteChange) => ActivityWrite | undefined,
) {
  return writes.flatMap((write) => {
    const row = rowOf(write);
    if (!row) return [];
    return row.lines.flatMap((line, index) => {
      // Keep a readable outcome even when the row cannot establish its origin.
      const cut = !!(row.cut || row.author.cut || line.cut);
      if (line.category !== 'fact' || line.provenance !== 'stated') return [];
      const quote = /^- \[fact\] (\{.*\}) #stated /.exec(line.text)?.[1];
      const message = quote && report(quote);
      return message
        ? [
            {
              write,
              line,
              message,
              quote,
              cut,
              key: JSON.stringify([write.id, line.line_id, index]),
            },
          ]
        : [];
    });
  });
}

type Entry = ReturnType<typeof reportsIn>[number];
interface SourceRow<T> {
  row: T;
  at: string | undefined;
}

async function source<T>(
  api: Pick<ApiClient, 'call'>,
  vault: string,
  note: string,
  heading: string,
  parse: (text: string) => T | undefined,
  signal?: AbortSignal,
): Promise<SourceRow<T>[]> {
  try {
    const page = await api.call('read', { vault, note, max_lines: 2000 }, signal ? { signal } : {});
    const { loc, text } = page;
    if (
      page.cut ||
      page.truncated ||
      loc.cut ||
      !('note' in loc) ||
      loc.note !== note ||
      loc.vault !== vault
    )
      return [];
    const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
    const checksum =
      'sha256:' + Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, '0')).join('');
    if (loc.checksum !== checksum) return [];
    const [title, ...lines] = text.split(/\r?\n/);
    if (title !== heading) return [];
    const records: SourceRow<T>[] = [];
    for (const [i, line] of lines.entries()) {
      if (!line.trim()) continue;
      const value = parse(line);
      if (!value) return [];
      records.push({ row: value, at: textPlace({ checksum, lines: [i + 2, i + 2] }) });
    }
    return records;
  } catch (error) {
    signal?.throwIfAborted();
    if (error instanceof ApiError && error.unauthorized) throw error;
    return [];
  }
}

// Build the entire index before following any links. A conflicting ID cannot
// establish an origin, whichever copy happened to arrive first.
function index<T extends Report | Receipt>(rows: SourceRow<T>[], id: (row: T) => string) {
  const byId = new Map<string, Map<string, SourceRow<T>>>();
  for (const source of rows) {
    const { row } = source;
    const key = JSON.stringify([row.claim, id(row)]);
    const variants = byId.get(key) ?? new Map<string, SourceRow<T>>();
    variants.set(JSON.stringify(row, Object.keys(row).sort()), source);
    byId.set(key, variants);
  }
  return (claim: string, name: string) => byId.get(JSON.stringify([claim, name]));
}

function resolve(messages: SourceRow<Report>[], receipts: SourceRow<Receipt>[], records: Replaced) {
  const parent = index(messages, (row) => row.report);
  const execution = index(receipts, (row) => row.run);
  return ({ write, line, quote, message }: Entry) => {
    const found = records.recordOf(write.vault, write.note, line.line_id);
    if (
      !found ||
      found.raw !== line.text ||
      found.line.category !== line.category ||
      found.line.provenance !== line.provenance ||
      found.line.cut ||
      found.line.loc.cut ||
      found.line.sources.length !== 1
    )
      return;
    const [citation] = found.line.sources;
    if (
      !citation?.resolved ||
      citation.cut ||
      citation.target !== 'Reports' ||
      !/^m[1-9]\d*$/.test(citation.at ?? '')
    )
      return;
    if (JSON.stringify(messages[Number(citation.at?.slice(1)) - 1]?.row) !== quote) return;
    const seen = new Set<string>();
    let next: string | undefined = message.report;
    while (next && !seen.has(next)) {
      seen.add(next);
      const variants = parent(message.claim, next);
      if (variants?.size !== 1) return;
      const row = variants.values().next().value?.row;
      if (row?.run) return execution(message.claim, row.run);
      next = row?.copy_of;
    }
  };
}

export interface Claim {
  key: string;
  vault: string;
  name: string;
  runs: Map<string, { receipt: SourceRow<Receipt>; entries: Entry[] }>;
  conflicts: Map<string, string[]>;
  unknown: Entry[];
  count: number;
}

export async function readReports(
  api: Pick<ApiClient, 'call'>,
  entries: Entry[],
  records: Replaced,
  budget: number,
  signal?: AbortSignal,
) {
  const vaults = [
    ...new Set(entries.filter((entry) => !entry.cut).map((entry) => entry.write.vault)),
  ].sort();
  const lookups = new Map<string, ReturnType<typeof resolve>>();
  await inTurn(
    vaults.slice(0, Math.floor(budget / 2)).map((vault) => async () => {
      const messages = await source(api, vault, 'sources/reports.md', '# Reports', report, signal);
      const receipts = await source(api, vault, 'sources/runs.md', '# Executions', receipt, signal);
      lookups.set(vault, resolve(messages, receipts, records));
    }),
    4,
  );
  const claims = new Map<string, Claim>();
  for (const entry of entries) {
    const {
      write: { vault },
      message: { claim: name },
    } = entry;
    const key = JSON.stringify([vault, name]);
    const claim: Claim = claims.get(key) ?? {
      key,
      vault,
      name,
      runs: new Map(),
      conflicts: new Map(),
      unknown: [],
      count: 0,
    };
    claims.set(key, claim);
    claim.count++;
    const variants = entry.cut ? undefined : lookups.get(vault)?.(entry);
    const receipt = variants?.values().next().value;
    if (!receipt || variants.size !== 1) {
      claim.unknown.push(entry);
      if (receipt && !claim.conflicts.has(receipt.row.run))
        claim.conflicts.set(
          receipt.row.run,
          [...new Set([...variants.values()].map((r) => r.row.result))].sort(),
        );
    } else {
      const group = claim.runs.get(receipt.row.run) ?? { receipt, entries: [] };
      group.entries.push(entry);
      claim.runs.set(receipt.row.run, group);
    }
  }
  return { claims: [...claims.values()], limited: lookups.size < vaults.length };
}
