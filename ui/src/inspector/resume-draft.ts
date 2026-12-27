import type { ApiClient } from '../api/client';
import type { Lines, LinksResult, NoteLoc, ObsLine, ReadResult, Session } from '../api/generated';
import { readToken } from '../api/token';
import {
  buildNote,
  holdsOn,
  isNoteDate,
  isSource,
  lineBody,
  parseLine,
  pointerText,
  textParts,
  type NoteView,
} from '../provenance';
import { wholeLines } from './useNote';

export function bytes(text: string): number {
  return new TextEncoder().encode(text).length;
}

// Quote note content as inert inline code, including any Markdown or backticks.
function quote(text: string): string {
  let fence = '`';
  for (const run of text.matchAll(/`+/g)) {
    if (run[0].length >= fence.length) fence = run[0] + '`';
  }
  return `${fence} ${text.replace(/[\r\n]/g, ' ')} ${fence}`;
}

function belongs(loc: NoteLoc, note: NoteView): boolean {
  return (
    !loc.cut && loc.vault === note.vault && loc.note === note.path && loc.checksum === note.checksum
  );
}

// buildNote joins spans for display. Never export a mixture of projects or revisions,
// or assume that a partial read included all the corrections and objections.
export function complete(note: NoteView, reads: readonly ReadResult[]): boolean {
  return (
    reads.at(-1)?.truncated === false &&
    reads.every(
      (read) =>
        !read.cut &&
        'note' in read.loc &&
        belongs(read.loc, note) &&
        (read.lines ?? []).every(
          (line) =>
            !line.cut &&
            belongs(line.loc, note) &&
            !line.author.cut &&
            !line.valid?.cut &&
            !line.sources.some((s) => s.cut) &&
            !line.anchors.some((a) => a.cut) &&
            !line.pointers.some((p) => p.cut) &&
            !line.superseded_by?.some((loc) => loc.cut),
        ),
    )
  );
}

// Only explicit categories supply actions. A correction might change a decision,
// a question or something else, so preserve its own label.
const priorities = [
  'Next action',
  'Decision',
  'Correction',
  'Open question',
  'Question cited by a decision',
  'Disputed',
  'Replacement unverified',
  'Needs review',
  'Affected file',
  'Rejected',
  'Unconfirmed',
];

function label(line: ObsLine, disputed: Set<string>): string | undefined {
  if (line.category === 'contradiction' || disputed.has(line.loc.line_id ?? '')) return 'Disputed';
  if (!line.valid || !line.provenance || line.pointers.some((p) => !p.resolved))
    return 'Needs review';
  if (line.provenance !== 'stated') return 'Unconfirmed';
  switch (line.category) {
    case 'decision':
      return 'Decision';
    case 'supersedes':
      return line.pointers.length ? 'Correction' : 'Needs review';
    case 'question':
      return 'Open question';
    case 'next':
    case 'todo':
    case 'follow-up':
      return 'Next action';
    case 'rejected':
      return 'Rejected';
    default:
      return line.anchors.length ? 'Affected file' : undefined;
  }
}

function item(kind: string, body: string, line: ObsLine, number: number, id: string): string {
  const { author, provenance, sources, anchors } = line;
  const by = author.chain.length > 1 ? author.chain.join(' → ') : author.actor;
  const cite = [
    quote(`L${number} #^${id}`),
    quote(`[${line.category}]`),
    `${author.kind} ${quote(by)}${author.origin === 'implicit' ? ' (implicit)' : ''}`,
    line.valid?.from ?? 'undated',
  ];
  for (const src of sources) {
    cite.push(
      src.resolved
        ? `source ${quote([src.target, src.at].filter(Boolean).join(' '))}`
        : 'source unavailable',
    );
  }
  for (const pin of anchors) cite.push(`code ${quote(pin.anchor)} (${pin.drift})`);
  if (!sources.length && !anchors.length) cite.push(line.unsourced ? 'owner fiat' : 'no source');
  return `- **${kind}** (${provenance ?? 'no provenance'}) ${quote(body)}  \n  ${cite.join(' · ')}\n`;
}

function select(note: NoteView, day: string, filter: string, historical: boolean) {
  const observations = note.rows.filter((row) => row.kind === 'observation');
  const byId = new Map<string, ObsLine>();
  // A decision record can cite the question that prompted it. A correction
  // need not repeat that link. A citation alone does not close the question.
  const decisionLinks = new Set<string>();
  for (const { line, raw } of observations) {
    if (line.loc.line_id) byId.set(line.loc.line_id, line);
    if (
      raw &&
      line.category === 'decision' &&
      line.provenance === 'stated' &&
      line.valid &&
      line.valid.from <= day
    ) {
      for (const part of textParts(lineBody(raw))) {
        if (part.kind === 'link') decisionLinks.add(part.text);
      }
    }
  }
  const local = (loc: NoteLoc) =>
    loc.line_id && belongs(loc, note) ? byId.get(loc.line_id) : undefined;
  const unverified = new Set<ObsLine>();
  const current = observations.filter(({ line, raw }) => {
    if (!line.superseded_by?.length) return holdsOn(line, day);
    if (line.valid && line.valid.from > day) return false;
    // valid.to may come from an inference. Only an explicit end or a dated,
    // stated replacement in this note can close an objection with certainty.
    const end = raw && parseLine(raw).effective?.to;
    if (end && end <= day) return false;
    for (const loc of line.superseded_by) {
      const newer = local(loc);
      const start = newer?.valid?.from ?? (!end ? line.valid?.to : undefined);
      if (start && start > day) continue;
      if (newer?.valid && newer.provenance === 'stated') return false;
      unverified.add(line);
    }
    return true;
  });
  // A filter or a small budget must never hide an objection and promote its target.
  const disputed = new Set<string>();
  for (const { line } of current) {
    for (const p of line.pointers) {
      if (p.type === 'contradicts') disputed.add(p.line_id);
    }
  }
  // Replacing a statement alone does not answer its objection. Set iteration
  // also visits added successors, once each, even on branches or cycles.
  for (const id of disputed) {
    for (const loc of byId.get(id)?.superseded_by ?? []) {
      const next = local(loc);
      if (next?.loc.line_id && (!next.valid || next.valid.from <= day))
        disputed.add(next.loc.line_id);
    }
  }

  const match = filter.trim().toLowerCase();
  const items = [];
  const visible = historical ? current.filter(({ line }) => holdsOn(line, day)) : current;
  let filtered = 0;
  let unresolved = 0;
  for (const { line, raw, number } of visible) {
    if (!raw || !line.loc.line_id) continue;
    const body = lineBody(raw);
    // A pointer back to this note names the project even on unrelated lines.
    if (
      match &&
      !body
        .replace(/\[\[[^[\]]+\]\]/g, (link) => (link.includes('#^') ? ' ' : link))
        .toLowerCase()
        .includes(match)
    ) {
      filtered++;
      continue;
    }
    const category = label(line, disputed);
    const status =
      category === 'Open question' && decisionLinks.has(pointerText(note.title, line.loc.line_id))
        ? 'Question cited by a decision'
        : category;
    const kind = unverified.has(line) ? 'Replacement unverified' : status;
    if (!kind || !body) continue;
    if (
      [
        'Open question',
        'Question cited by a decision',
        'Disputed',
        'Needs review',
        'Unconfirmed',
        'Replacement unverified',
      ].includes(kind)
    )
      unresolved++;
    items.push({
      id: line.loc.line_id,
      number,
      kind,
      rank: priorities.indexOf(kind),
      text: item(
        status && unverified.has(line) ? `${status} · ${kind}` : kind,
        body,
        line,
        number,
        line.loc.line_id,
      ),
    });
  }
  items.sort((a, b) => a.rank - b.rank);
  return { items, match, observations, visible, filtered, unresolved };
}

/** Only observations of this note. No source bodies, session evidence or linked notes. */
export function handoff(
  note: NoteView,
  day: string,
  filter: string,
  budget: number,
  historical = false,
) {
  const { items, match, observations, visible, filtered, unresolved } = select(
    note,
    day,
    filter,
    historical,
  );
  const scope = match ? `Limited to text ${quote(filter.trim())}. ` : '';
  const heading = `# Resume ${quote(`${note.vault ?? ''}/${note.path}`)} · ${day}\n${quote(note.checksum)}\n\nThis note only. ${scope}No linked notes, source bodies or session history.\n\n`;
  const other = visible.length - filtered - items.length;
  const remaining = new Map<string, number>();
  for (const { kind } of items) remaining.set(kind, (remaining.get(kind) ?? 0) + 1);
  const summary = (included: number) => {
    const omitted = [...remaining].filter(([, count]) => count).map(([kind]) => kind);
    const kinds = omitted.length ? ` (${omitted.join(', ')})` : '';
    return `\nUnresolved: ${unresolved}. Omitted at generation: ${observations.length - visible.length} replaced or outside date, ${filtered} filtered, ${other} other or incomplete, ${items.length - included} over budget${kinds}.`;
  };
  let size = bytes(heading);
  const included: string[] = [];
  const citations: Citation[] = [];
  for (const { id, number, kind, text } of items) {
    const cost = bytes(text);
    const count = remaining.get(kind) ?? 0;
    remaining.set(kind, count - 1);
    if (size + cost + bytes(summary(included.length + 1)) > budget) {
      remaining.set(kind, count);
      continue;
    }
    included.push(text);
    citations.push({ id, number });
    size += cost;
  }
  const report = summary(included.length);
  return {
    markdown: included.length ? heading + included.join('') + report : '',
    report,
    citations,
  };
}

// A links walk at depth > 1 can expand entire notes. Take one incoming hop
// per line instead, and fetch only the exact lines that supersede it.
const MAX_LINES = 64;
const MAX_EDGES = 50;

function sameLine(a: NoteLoc, b: NoteLoc) {
  return (
    a.vault === b.vault &&
    a.note === b.note &&
    a.checksum === b.checksum &&
    a.line_id === b.line_id &&
    a.lines?.[0] === b.lines?.[0] &&
    a.lines?.[1] === b.lines?.[1]
  );
}

function timing(valid: ObsLine['valid'], day: string) {
  const date = (value: string) => value.length === 10 && isNoteDate(value);
  if (!valid || !date(valid.from) || (valid.to !== undefined && !date(valid.to)))
    throw new Error('Unknown effective dates');
  const { from, to } = valid;
  if (to && to < from)
    return `${to > day ? 'withdrawal scheduled for' : 'withdrawn on'} ${to} before start ${from}`;
  const state = from > day ? 'future' : to && to <= day ? 'ended' : 'in date range';
  return `${state} · from ${from}${to ? ` until ${to} (exclusive)` : ''}`;
}

async function incomingAt(api: ApiClient, fresh: NoteView, line: ObsLine, signal: AbortSignal) {
  const { vault, note, line_id } = line.loc;
  if (!line_id) throw new Error('Missing line id');
  const page: Partial<LinksResult> = await api.call(
    'links',
    {
      vault,
      note,
      line_id,
      kind: ['relation'],
      direction: 'in',
      depth: 1,
      limit: MAX_EDGES,
      verbosity: 'concise',
    },
    { signal },
  );
  if (
    page.cut ||
    page.more !== false ||
    page.cursor !== undefined ||
    !Array.isArray(page.edges) ||
    page.edges.length > MAX_EDGES ||
    (page.vaults && !page.vaults.includes(vault))
  )
    throw new Error('Incomplete links');
  const found: NoteLoc[] = [];
  for (const edge of page.edges) {
    const { from, to } = edge;
    if (
      edge.cut ||
      from.cut ||
      to.cut ||
      edge.by?.cut ||
      edge.kind !== 'relation' ||
      edge.depth !== 1 ||
      !edge.name ||
      !('note' in from) ||
      from.vault !== vault ||
      !('note' in to) ||
      to.line_id !== line_id ||
      !(
        sameLine(to, line.loc) ||
        (note === fresh.path &&
          fresh.rows.some((row) => row.kind === 'observation' && sameLine(row.line.loc, to)))
      )
    )
      throw new Error('Inconsistent links');
    if (edge.name === 'supersedes') found.push(from);
  }
  if (line.superseded_by?.some((loc) => !found.some((by) => sameLine(loc, by))))
    throw new Error('Missing incoming link');
  return found;
}

async function corrections(
  api: ApiClient,
  fresh: NoteView,
  citations: Citation[],
  day: string,
  signal: AbortSignal,
  check: () => void,
) {
  const { vault, path } = fresh;
  if (!vault) throw new Error('Missing vault');
  const local = fresh.rows.filter((row) => row.kind === 'observation');
  const revisions = new Map([[path, fresh.checksum]]);
  const queue = new Map<string, (typeof local)[number]>();
  const key = (loc: NoteLoc) => JSON.stringify([loc.note, loc.line_id]);
  // Identical observations share an id and an incoming links list (contract 4.4).
  const ids = new Set(citations.map(({ id }) => id));
  for (const row of local) {
    if (row.line.loc.line_id && ids.has(row.line.loc.line_id)) queue.set(key(row.line.loc), row);
  }
  if (queue.size > MAX_LINES) throw new Error('Too many citations');

  const replacement = async (loc: NoteLoc) => {
    const { note, lines, checksum } = loc;
    if (
      !note ||
      isSource(note) ||
      !checksum ||
      !loc.line_id ||
      !lines ||
      !Number.isSafeInteger(lines[0]) ||
      lines[0] < 1 ||
      lines[0] !== lines[1] ||
      (revisions.has(note) && revisions.get(note) !== checksum)
    )
      throw new Error('Invalid replacement location');
    revisions.set(note, checksum);
    const known = queue.get(key(loc));
    if (known && sameLine(known.line.loc, loc)) return known;
    if (!known && queue.size >= MAX_LINES) throw new Error('Too many corrections');
    let row;
    if (note === path) row = local.find((item) => sameLine(item.line.loc, loc));
    else {
      check();
      const read = await api.call(
        'read',
        { vault, note, lines, verbosity: 'detailed' },
        { signal },
      );
      check();
      const span = buildNote([read]);
      if (
        !span ||
        !complete(span, [read]) ||
        read.next ||
        (read.vaults && !read.vaults.includes(vault)) ||
        read.lines?.length !== 1 ||
        !('note' in read.loc) ||
        read.loc.lines?.[0] !== lines[0] ||
        read.loc.lines[1] !== lines[1]
      )
        throw new Error('Incomplete correction');
      row = span.rows.find((item) => item.kind === 'observation');
    }
    if (!row?.raw || !sameLine(row.line.loc, loc)) throw new Error('Missing replacement');
    queue.set(key(loc), row);
    return row;
  };

  const evidence = [];
  // Map iteration includes newly discovered corrections, even when a
  // withdrawal itself is replaced. Shared successors and cycles expand once.
  for (const { line, raw, number } of queue.values()) {
    const { note, line_id } = line.loc;
    if (!line_id || !raw) throw new Error('Missing statement');
    check();
    const found = await incomingAt(api, fresh, line, signal);
    check();
    for (const from of found) {
      if (evidence.length >= MAX_LINES) throw new Error('Too many corrections');
      const next = await replacement(from);
      if (
        !next.raw ||
        next.line.category !== 'supersedes' ||
        !next.line.pointers.some(
          (p) => p.resolved && p.type === 'supersedes' && p.line_id === line_id,
        )
      )
        throw new Error('Unresolved correction');
      const target = `${note} L${number} #^${line_id} · ${lineBody(raw)}`;
      const by = `${from.note} L${next.number} #^${from.line_id} · ${next.line.provenance ?? 'no provenance'} · ${timing(next.line.valid, day)} · ${lineBody(next.raw)}`;
      evidence.push({ label: `${target} — correction in ${by}`, line: next.line });
    }
  }
  return evidence;
}

// Bracket the whole check, including the links walk, with access checks.
export async function reread(
  api: ApiClient,
  viewer: Session,
  note: NoteView,
  citations: Citation[],
  day: string,
  signal: AbortSignal,
) {
  const token = readToken();
  const check = () => {
    signal.throwIfAborted();
    if (readToken() !== token) throw new Error('Session changed');
  };
  const { vault, path } = note;
  if (!vault) throw new Error('Missing vault');
  const access = ({ mode, caller, vaults, tools, cut }: Session) => {
    if (
      cut ||
      caller.cut ||
      vaults.cut ||
      !vaults.read.includes(vault) ||
      !tools.includes('read') ||
      !tools.includes('links')
    )
      throw new Error('Read access unavailable');
    return JSON.stringify([mode, caller.actor, caller.chain, caller.identity_trust, vaults.read]);
  };
  const expected = access(viewer);
  const verify = async () => {
    check();
    const current = await api.session({ signal });
    check();
    if (access(current) !== expected) throw new Error('Read access changed');
  };
  await verify();
  const reads: ReadResult[] = [];
  let lines: Lines | undefined;
  do {
    check();
    const span = wholeLines(
      await api.call(
        'read',
        { vault, note: path, verbosity: 'detailed', ...(lines && { lines }) },
        { signal },
      ),
    );
    check();
    const { loc, next } = span;
    const start = lines?.[0] ?? 1;
    if (
      !('note' in loc) ||
      loc.vault !== vault ||
      loc.note !== path ||
      !loc.checksum ||
      !span.lines ||
      (loc.lines?.[0] ?? 1) !== start ||
      span.cut ||
      (span.vaults && !span.vaults.includes(vault)) ||
      (span.truncated &&
        (!next || next[0] <= start || next[0] !== (loc.lines?.[1] ?? 0) + 1 || next[0] > next[1]))
    )
      throw new Error('Incomplete note');
    reads.push(span);
    lines = span.truncated ? next : undefined;
  } while (lines);
  const fresh = buildNote(reads);
  if (!fresh || !complete(fresh, reads)) throw new Error('Inconsistent note');
  const incoming = await corrections(api, fresh, citations, day, signal, check);
  await verify();
  return { fresh, incoming };
}

interface Citation {
  id: string;
  number: number;
}

// Compare only the statements that fit the original budget, even after free
// edits. A new checksum alone changes the heading, not every statement.
function evidence(note: NoteView, day: string, historical: boolean, citations: Citation[]) {
  const { observations, items } = select(note, day, '', historical);
  // Identical lines share an id (contract 4.4). Prefer the exact cited line.
  const rows = new Map(observations.map((row) => [row.number, row]));
  const byId = new Map(observations.map((row) => [row.line.loc.line_id, row]));
  const rendered = new Map(items.map((item) => [item.number, item.text]));
  return citations.map(({ id, number }) => {
    const exact = rows.get(number);
    const row = exact?.line.loc.line_id === id ? exact : byId.get(id);
    if (!row) return undefined;
    if (!row.raw) throw new Error('Missing text');
    const { loc, ...record } = row.line;
    return {
      statement: `L${row.number} #^${loc.line_id} · ${lineBody(row.raw)}`,
      rendered: rendered.get(row.number),
      record,
    };
  });
}

export function review(
  note: NoteView,
  fresh: NoteView,
  day: string,
  historical: boolean,
  citations: Citation[],
  incoming: Awaited<ReturnType<typeof corrections>>,
) {
  const before = evidence(note, day, historical, citations);
  const after = evidence(fresh, day, historical, citations);
  const changes: string[] = [];
  for (const [index, old] of before.entries()) {
    const now = after[index];
    if (!old || (!now && note.checksum === fresh.checksum)) throw new Error('Missing citation');
    if (JSON.stringify(old) === JSON.stringify(now)) continue;
    const reasons: string[] = [];
    if (!now) reasons.push('No longer found in this note.');
    else {
      if (old.record.superseded_by?.length && !now.record.superseded_by?.length)
        reasons.push('Previous replacement no longer visible.');
      if (now.record.valid && JSON.stringify(old.record.valid) !== JSON.stringify(now.record.valid))
        reasons.push(`Effective dates changed — ${timing(now.record.valid, day)}.`);
      if (JSON.stringify(old.record.anchors) !== JSON.stringify(now.record.anchors))
        reasons.push('Code anchor evidence changed.');
      if (!reasons.length) reasons.push('Statement or evidence changed.');
    }
    changes.push(`${old.statement} — ${reasons.join(' ')}`);
  }
  for (const item of incoming) changes.push(item.label);
  return { key: JSON.stringify([fresh.checksum, after, incoming]), changes };
}
