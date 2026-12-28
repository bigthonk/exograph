// How deep the memory of a topic goes, as three separate facts: what stands behind it, over
// how long it was written down, and what is still open. They are never added into a score,
// and none of them is a count of notes: ten notes that cite one source rest on one source.

import { describeAnchor } from '../../provenance';
import { inScope } from '../../briefing/scope';
import { byDay, holds, indexOf, isDated, type Index, type Line } from './records';
import { disputes, type Dispute } from './current';
import type { History, Measure, NoteRecord, Options, Topic, TopicDepth } from './types';

const plural = (n: number, one: string, many = `${one}s`) => `${String(n)} ${n === 1 ? one : many}`;

/** One topic for each top folder of the notes given; notes at a vault's top have none. */
export function folderTopics(notes: readonly NoteRecord[]): Topic[] {
  const topics = new Map<string, { id: string; label: string; vault: string; notes: string[] }>();
  for (const { vault, path } of notes) {
    const slash = path.indexOf('/');
    if (slash < 1) continue;
    const label = path.slice(0, slash);
    const id = JSON.stringify([vault, label]);
    const topic = topics.get(id) ?? { id, label, vault, notes: [] };
    topic.notes.push(path);
    topics.set(id, topic);
  }
  return [...topics.values()].sort((a, b) => (a.id < b.id ? -1 : 1));
}

function breadth(lines: Line[], index: Index, looked: boolean, part: string): Measure {
  const sources = new Set<string>();
  const code = new Set<string>();
  const backed: Line[] = [];
  for (const line of lines) {
    // From the links alone: they name a source by its path, and a line by any of its names.
    const cited = index.cites.get(line.key) ?? [];
    // An anchor into code that is gone, or not here to compare, supports nothing today.
    const anchors = line.record.anchors.filter((a) => a.drift === 'none' || a.drift === 'changed');
    for (const source of cited) sources.add(source);
    for (const { anchor } of anchors) code.add(describeAnchor(anchor)?.place ?? anchor);
    if (cited.length + anchors.length > 0) backed.push(line);
  }
  const files = plural(code.size, 'code file');
  const evidence = backed.map((line) => line.ref);
  if (!looked) {
    return {
      value: null,
      summary: `${files}${part}, sources not looked at`,
      explanation: `Different code files cited by lines that still hold. Which sources they cite is in the links between notes, and those were not looked at.`,
      evidence,
    };
  }
  const missing = index.linked
    ? ''
    : ' Not all of the links to sources were read, so there may be more.';
  return {
    value: sources.size + code.size,
    summary: `${plural(sources.size, 'source')} and ${files}${index.linked ? part : ' in what was read'}`,
    explanation: `Different sources and code files cited by lines that still hold: ${String(backed.length)} of ${String(lines.length)} cite any. A source counts once, however often and by whatever name it is cited.${missing} Two sources that copy each other cannot be told apart here.`,
    evidence,
  };
}

function continuity(lines: Line[], part: string): Measure {
  const dated = lines.filter(isDated).sort(byDay);
  const [first] = dated;
  const last = dated.at(-1);
  if (!first || !last) {
    return {
      value: null,
      summary: 'Not known',
      explanation: 'No line here has a server record of when it was written down.',
      evidence: [],
    };
  }
  const months = new Map(dated.map((line) => [line.day.slice(0, 7), line.ref]));
  const span = first.day === last.day ? `on ${first.day}` : `from ${first.day} to ${last.day}`;
  const left = lines.length - dated.length;
  const leftOut =
    left === 0 ? '' : ` ${plural(left, 'line has', 'lines have')} no such record and are left out.`;
  return {
    value: months.size,
    summary: `${plural(months.size, 'month')} with new lines${part}`,
    explanation: `Lines still here were written down ${span}, by the server’s own record. Months without any are not held against the topic.${leftOut}`,
    evidence: [...months.values()],
  };
}

/**
 * An objection is open, closed, or replaced in a way that cannot be checked: the line it
 * objects to, or what replaced one of the two, was not read.
 */
function questions(lines: Line[], found: readonly Dispute[], part: string): Measure {
  const asked = lines.filter((line) => line.record.category === 'question');
  const inState = (state: Dispute['state']) =>
    new Set(found.filter((d) => d.state === state).map((d) => d.objection));
  const open = inState('open');
  const unchecked = [...inState('unknown')].filter((line) => !open.has(line));
  const count = asked.length + open.size;
  const known =
    count > 0
      ? `${plural(count, 'open question')}${part}`
      : unchecked.length > 0
        ? `None found${part}`
        : `None${part || ' on record'}`;
  const doubt =
    unchecked.length === 0
      ? ''
      : ` ${plural(unchecked.length, 'more objection was', 'more objections were')} replaced, but the lines that would show whether that settled the matter were missing or could not be dated with certainty.`;
  return {
    value: count === 0 && unchecked.length > 0 ? null : count,
    summary: unchecked.length > 0 ? `${known}, ${String(unchecked.length)} not checked` : known,
    explanation: `${plural(asked.length, 'question')} that nothing has replaced, and ${plural(open.size, 'objection')} not settled by a stated line that replaced both sides.${doubt} Only what somebody wrote down as a question or an objection is counted.`,
    evidence: [...asked, ...open, ...unchecked].map((line) => line.ref),
  };
}

export function topicDepth(
  topics: readonly Topic[],
  history: History,
  options: Options,
): TopicDepth[] {
  const index = indexOf(history, options);
  const found = disputes(index);
  // Not "at least": what was not read may settle a question as well as add one.
  const part = index.complete ? '' : ' in what was read';
  return topics.flatMap((topic) => {
    const notes = new Set(topic.notes);
    const lines = [...index.lines.values()]
      .filter((l) => l.ref.vault === topic.vault && notes.has(l.ref.note))
      .filter((l) => inScope(history.scope, l.ref.vault, l.ref.note))
      .sort((a, b) => (a.key < b.key ? -1 : 1));
    // Nothing of it is here to read: said by leaving it out, not by a row of zeros.
    if (lines.length === 0) return [];
    const standing = lines.filter((line) => holds(index, line));
    const own = new Set(lines.map((line) => line.key));
    return [
      {
        id: topic.id,
        label: topic.label,
        breadth: breadth(standing, index, history.links !== undefined, part),
        continuity: continuity(lines, part),
        questions: questions(
          standing,
          found.filter((d) => own.has(d.objection.key)),
          part,
        ),
      },
    ];
  });
}
