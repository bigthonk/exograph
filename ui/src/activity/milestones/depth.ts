// How deep the memory of a topic goes, as three separate facts: what stands behind it, over
// how long it was written down, and what is still open. They are never added into a score,
// and none of them is a count of notes: ten notes that cite one source rest on one source.

import { describeAnchor, isSuperseded } from '../../provenance';
import { inScope } from '../../briefing/scope';
import { byDay, byPath, disputes, holds, indexOf, isDated, named, type Line } from './records';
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

function breadth(lines: Line[], history: History, part: string): Measure {
  const sources = new Set<string>();
  const code = new Set<string>();
  const backed: Line[] = [];
  const listed = [...(history.sources ?? [])].sort(byPath);
  for (const line of lines) {
    const cited = line.record.sources.filter((source) => source.resolved);
    // An anchor into code that is gone, or not here to compare, supports nothing today.
    const anchors = line.record.anchors.filter((a) => a.drift === 'none' || a.drift === 'changed');
    for (const { target } of cited) {
      // A source can be cited by title in one line and by path in the next.
      const [known] = named(
        listed.filter((source) => source.vault === line.ref.vault),
        target,
      );
      sources.add(known?.path ?? target);
    }
    for (const { anchor } of anchors) code.add(describeAnchor(anchor)?.place ?? anchor);
    if (cited.length + anchors.length > 0) backed.push(line);
  }
  const value = sources.size + code.size;
  const names =
    history.sources === undefined
      ? 'The list of sources was not looked at, so one cited by two names counts twice.'
      : 'A source counts once, however often and by whatever name it is cited.';
  return {
    value,
    summary: `${plural(sources.size, 'source')} and ${plural(code.size, 'code file')}${part}`,
    explanation: `Different sources and code files cited by lines that still hold: ${String(backed.length)} of ${String(lines.length)} cite any. ${names} Two sources that copy each other cannot be told apart here.`,
    evidence: backed.map((line) => line.ref),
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

function questions(lines: Line[], open: Line[], part: string): Measure {
  const asked = lines.filter((line) => line.record.category === 'question');
  const count = asked.length + open.length;
  return {
    value: count,
    summary:
      count === 0 ? `None${part || ' on record'}` : `${plural(count, 'open question')}${part}`,
    explanation: `${plural(asked.length, 'question')} that nothing has replaced, and ${plural(open.length, 'objection')} not settled by a stated line that replaced both sides. Only what somebody wrote down as a question or an objection is counted.`,
    evidence: [...asked, ...open].map((line) => line.ref),
  };
}

export function topicDepth(
  topics: readonly Topic[],
  history: History,
  options: Options,
): TopicDepth[] {
  const index = indexOf(history, options);
  const found = disputes(index);
  const paired = new Set(found.map(({ objection }) => objection.key));
  const unsettled = new Set(found.flatMap((d) => (d.settled ? [] : [d.objection.key])));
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
    // An objection whose line was found is open until settled, also when it was reworded.
    const open = lines.filter(
      (line) =>
        line.record.category === 'contradiction' &&
        (paired.has(line.key) ? unsettled.has(line.key) : !isSuperseded(line.record)),
    );
    return [
      {
        id: topic.id,
        label: topic.label,
        breadth: breadth(standing, history, part),
        continuity: continuity(lines, part),
        questions: questions(standing, open, part),
      },
    ];
  });
}
