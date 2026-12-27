// Revision of a question and its exact line citations. A note checksum would
// wake every question in the note when a writer appended an unrelated line.
import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc } from '../../api/generated';
import { inTurn } from '../../briefing/load';
import { keyOf, type Question, type Ref } from './questions';
import type { Replaced } from './replaced';

const endpoint = (loc: NoteLoc) => [loc.vault, loc.note, loc.line_id ?? loc.checksum];

/** Follow later corrections too, including those that start on a future day. */
function evidenceOf(question: Question, records: Replaced) {
  const refs = new Map<string, Ref>([[keyOf(question), question]]);
  for (const { ref } of question.links) if (ref) refs.set(keyOf(ref), ref);
  for (const ref of refs.values()) {
    const found = records.recordOf(ref.vault, ref.note, ref.line);
    for (const { vault, note, line_id } of found?.line.superseded_by ?? []) {
      if (!line_id) continue;
      const next = { vault, note, line: line_id };
      refs.set(keyOf(next), next);
    }
  }
  return refs;
}

export async function readEvidence(
  api: Pick<ApiClient, 'call'>,
  questions: Question[],
  records: Replaced,
  budget: number,
  signal?: AbortSignal,
) {
  const refs = new Map<string, Ref>();
  for (const question of questions) {
    for (const [key, ref] of evidenceOf(question, records)) refs.set(key, ref);
  }
  const digests = new Map<string, string>();
  let limited = false;
  const check = async (key: string, { vault, note, line: id }: Ref) => {
    const found = records.recordOf(vault, note, id);
    if (found?.raw === undefined) return;
    const { line, raw } = found;
    const { category, valid, sources, pointers, anchors, superseded_by: by = [] } = line;
    if (
      line.cut ||
      line.loc.cut ||
      line.author.cut ||
      valid?.cut ||
      sources.some((s) => s.cut || !s.resolved) ||
      pointers.some((p) => p.cut || !p.resolved) ||
      anchors.some((a) => a.cut || a.drift === 'unresolved' || a.drift === 'gone') ||
      by.some((loc) => loc.cut || !loc.line_id)
    )
      return;
    if (budget-- <= 0) {
      limited = true;
      return;
    }
    try {
      // Incoming contradictions and endorsements need not be in Activity.
      const page = await api.call(
        'links',
        {
          vault,
          note,
          line_id: id,
          direction: 'both',
          depth: 1,
          kind: ['relation'],
          limit: 100,
        },
        signal ? { signal } : {},
      );
      if (page.cut || page.more || !page.edges) return;
      const relations: string[] = [];
      for (const edge of page.edges) {
        const { from, to, name } = edge;
        if (edge.cut || from.cut || to.cut || !('note' in from) || !('note' in to)) return;
        if (to.line_id || name === 'src')
          relations.push(JSON.stringify([name, endpoint(from), endpoint(to)]));
      }
      const bytes = new TextEncoder().encode(
        JSON.stringify([
          key,
          raw,
          category,
          line.write_id,
          valid,
          sources,
          pointers,
          anchors.map((a) => [a.anchor, a.drift, a.basis]),
          by.map(endpoint),
          relations.sort(),
        ]),
      );
      const hash = await crypto.subtle.digest('SHA-256', bytes);
      digests.set(
        key,
        Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, '0')).join(''),
      );
    } catch (error) {
      signal?.throwIfAborted();
      if (error instanceof ApiError && error.unauthorized) throw error;
      // No complete answer or no Web Crypto. Never hide a question on that basis.
    }
  };
  await inTurn(
    [...refs].map(
      ([key, ref]) =>
        () =>
          check(key, ref),
    ),
    4,
  );
  return { digests, limited };
}

/** Effective dates can cross midnight while the same reading stays open. */
export function revisionOf(
  question: Question,
  records: Replaced,
  digests: Map<string, string>,
  day: string,
) {
  const parts: string[] = [];
  if (question.links.some((link) => !link.ref)) return;
  for (const [key, ref] of evidenceOf(question, records)) {
    const digest = digests.get(key);
    const found = records.recordOf(ref.vault, ref.note, ref.line);
    if (!digest || !found) return;
    if (
      key === keyOf(question) &&
      (found.raw !== question.activity.text || found.line.category !== question.activity.category)
    )
      return;
    const { valid } = found.line;
    const fate = records.of(ref.vault, ref.note, ref.line, day);
    if (fate.state === 'unchecked' || (fate.state === 'replaced' && !fate.confirmed)) return;
    const period =
      valid && day < valid.from ? 'future' : valid?.to && day >= valid.to ? 'past' : 'current';
    parts.push(digest, period, fate.state);
  }
  return parts.join('.');
}
