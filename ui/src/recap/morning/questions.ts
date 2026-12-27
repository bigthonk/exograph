// Questions in the same Activity window as the recap, including late writes.
// A line id alone is not a citation: copies can exist in several notes and vaults.
import type { ActivityLine, ActivityWrite, GraphNote, ObsLine } from '../../api/generated';
import { decisionText } from '../../atlas/decisionText';
import { noteKey } from '../../atlas/layout';
import { linkTarget, textParts } from '../../provenance';
import type { WriteChange } from '../window';
import type { Replaced } from './replaced';

export interface Ref {
  vault: string;
  note: string;
  line: string;
}

export interface Question extends Ref {
  activity: ActivityLine;
  late: boolean;
  links: { title: string; id: string; ref: Ref | undefined }[];
}

export const keyOf = ({ vault, note, line }: Ref) => JSON.stringify([vault, note, line]);

/** Ask for detailed records even in an untouched note: Activity has neither validity
 * nor the state of a citation. Only a unique name in a complete listing is safe. */
export function questionsIn(
  writes: WriteChange[],
  rowOf: (write: WriteChange) => ActivityWrite | undefined,
  listed: Iterable<GraphNote>,
  since: number,
  saved: Ref[],
) {
  let names: Map<string, string | null> | undefined;
  const pathOf = (vault: string, title: string) => {
    if (!names) {
      names = new Map();
      for (const note of listed) {
        for (const name of [note.title, note.path, note.path.replace(/\.md$/, '')]) {
          const key = noteKey(note.vault, name);
          names.set(key, names.has(key) && names.get(key) !== note.path ? null : note.path);
        }
      }
    }
    return names.get(noteKey(vault, title));
  };

  const citations: Ref[] = [];
  const detailed = new Set<string>();
  const questions = new Map<string, Question>();
  const add = (
    { vault, note }: Pick<Ref, 'vault' | 'note'>,
    activity: ActivityLine,
    late: boolean,
  ) => {
    if (activity.category !== 'question' && activity.category !== 'contradiction') return;
    const here = { vault, note, line: activity.line_id };
    if (questions.has(keyOf(here))) return;
    detailed.add(noteKey(vault, note));
    const links = textParts(activity.text).flatMap((part) => {
      if (part.kind !== 'link') return [];
      const { title, lineId } = linkTarget(part.target);
      if (!lineId) return [];
      const path = pathOf(vault, title);
      const ref = path ? { vault, note: path, line: lineId } : undefined;
      if (ref) {
        citations.push(ref);
        detailed.add(noteKey(vault, ref.note));
      }
      return [{ title, id: lineId, ref }];
    });
    questions.set(keyOf(here), { ...here, activity, late, links });
  };
  for (const write of writes) {
    for (const activity of rowOf(write)?.lines ?? []) add(write, activity, write.at <= since);
  }
  const carried = saved.filter((ref) => !questions.has(keyOf(ref)));
  for (const ref of carried) detailed.add(noteKey(ref.vault, ref.note));
  // Past the window the only words we can show are those we read again now.
  function citationsOf(recordOf: Replaced['recordOf']) {
    for (const ref of carried) {
      const found = recordOf(ref.vault, ref.note, ref.line);
      if (found?.raw === undefined || found.line.cut) continue;
      const { category, provenance } = found.line;
      add(ref, { line_id: ref.line, category, provenance, text: found.raw }, false);
    }
    return citations;
  }
  return { questions, citationsOf, detailed, carried };
}

function support(line: ObsLine) {
  if (
    line.sources.some((s) => !s.resolved) ||
    line.anchors.some((a) => a.drift === 'gone' || a.drift === 'unresolved')
  )
    return 'Missing support. A citation could not be verified.';
  if (!line.sources.length && !line.anchors.length && line.unsourced === undefined)
    return 'Missing support. No evidence cited.';
  return '';
}

interface Group {
  key: string;
  vault: string;
  note: string;
  decision?: { line: string; words: string; support: string; replaced: boolean };
  items: Map<string, Question & { reason: string; support: string }>;
}

export function openQuestions(questions: Question[], records: Replaced, day: string) {
  const groups = new Map<string, Group>();
  const incomplete = new Set<string>();
  const record = (ref: Ref) => records.recordOf(ref.vault, ref.note, ref.line);
  const status = (ref: Ref) => {
    const fate = records.of(ref.vault, ref.note, ref.line, day);
    if (fate.state !== 'replaced') return fate.state;
    return fate.confirmed ? 'replaced' : 'unchecked';
  };
  for (const question of questions) {
    const { vault, note, activity, links } = question;
    const line = record(question)?.line;
    const dispute = activity.category === 'contradiction';
    const state = status(question);
    if (state === 'replaced' || (line?.valid?.to && line.valid.to <= day)) continue;
    const unchecked = !line || line.cut || activity.cut || state === 'unchecked';
    // Only the record says which links are disputed. Repeating a link in the text
    // neither adds a dispute nor accounts for a different pointer we could not read.
    const refs = dispute
      ? (line?.pointers ?? [])
          .filter((p) => p.type === 'contradicts')
          .map((p) =>
            p.resolved && !p.cut
              ? links.find((link) => link.title === p.target && link.id === p.line_id)?.ref
              : undefined,
          )
      : links.map((link) => link.ref);
    const targets = refs.flatMap((ref) => {
      const found = ref && record(ref);
      if (!ref || !found || found.line.cut || found.raw === undefined) return [];
      return [{ ref, found, state: status(ref) }];
    });
    const missing =
      targets.length !== refs.length || targets.some((target) => target.state === 'unchecked');
    // As in briefing/digest, a dispute also ends when every disputed line was replaced.
    if (
      dispute &&
      !unchecked &&
      !missing &&
      targets.length > 0 &&
      targets.every((t) => t.state === 'replaced')
    )
      continue;
    if (unchecked || missing) incomplete.add(keyOf(question));
    const item = {
      ...question,
      reason:
        unchecked || (dispute && missing)
          ? 'Resolution not checked'
          : dispute
            ? 'Disagreement'
            : 'Unanswered question',
      support: !line || line.cut ? '' : support(line),
    };
    const decisions = targets.filter(({ found }) =>
      ['decision', 'supersedes'].includes(found.line.category),
    );
    if (!decisions.length) {
      const key = noteKey(vault, note);
      const group = groups.get(key) ?? { key, vault, note, items: new Map() };
      group.items.set(keyOf(question), item);
      groups.set(key, group);
    }
    for (const { ref, found, state } of decisions) {
      const key = keyOf(ref);
      const group = groups.get(key) ?? {
        key,
        vault,
        note: ref.note,
        decision: {
          line: ref.line,
          words: decisionText(found),
          support: support(found.line),
          replaced: state === 'replaced',
        },
        items: new Map(),
      };
      group.items.set(keyOf(question), item);
      groups.set(key, group);
    }
  }
  return { groups: [...groups.values()], incomplete };
}
