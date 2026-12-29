import { currentDay } from '../../provenance';
import type { Reminder } from './deferred';
import { revisionOf } from './evidence';
import { keyOf, openQuestions } from './questions';
import type { Reading } from './read';

/** A reminder may hide a row from several decision groups, but only once from the queue. */
export function queueOf(reading: Reading, saved: Reminder[], today: string, partial: boolean) {
  const { questions, replaced, evidence } = reading;
  const day = currentDay(replaced.written);
  const { groups, incomplete } = openQuestions(questions, replaced, day);
  const open = new Set(groups.flatMap((group) => [...group.items.keys()]));
  const revisions = new Map<string, string>();
  let uncertain = partial || !!replaced.gap || incomplete.size > 0;
  if (!partial) {
    for (const question of questions) {
      const key = keyOf(question);
      if (!open.has(key) || incomplete.has(key)) continue;
      const revision = revisionOf(question, replaced, evidence.digests, day);
      if (revision) revisions.set(key, revision);
      // Without reminders these checks only determine whether to offer Defer.
      else if (saved.length) uncertain = true;
    }
  }
  const byKey = new Map(questions.map((question) => [keyOf(question), question]));
  const deferred = saved.map((reminder) => {
    const key = keyOf(reminder);
    const question = byKey.get(key);
    const record = replaced.recordOf(reminder.vault, reminder.note, reminder.line);
    const words = question?.activity.text ?? (record?.line.cut ? undefined : record?.raw);
    if (words === undefined) uncertain = true;
    return { key, reminder, words, open: open.has(key) };
  });
  const hidden = new Set<string>();
  const notices = new Map<string, string>();
  for (const { key, reminder, words } of deferred) {
    if (words === undefined) notices.set(key, 'Question unavailable');
    else if (!byKey.has(key)) notices.set(key, 'Line changed');
    else if (!open.has(key)) notices.set(key, 'No longer open');
    else if (!revisions.has(key))
      notices.set(key, 'Deferral paused until the evidence can be checked');
    else if (today >= reminder.until)
      notices.set(key, today === reminder.until ? 'Due today' : 'Overdue');
    else if (revisions.get(key) !== reminder.revision) notices.set(key, 'Evidence changed');
    else hidden.add(key);
  }
  for (const group of groups) {
    for (const key of group.items.keys()) if (hidden.has(key)) group.items.delete(key);
  }
  return {
    groups: groups.filter((group) => group.items.size),
    incomplete: uncertain,
    deferred,
    notices,
    revisions,
  };
}
