// What the card says of a line: why it matters today, and when it is from. Each sentence
// restates a fact of the record or of the calendar, and claims nothing beyond it.

import type { Original, Reason } from './candidates';
import { agoText } from './day';
import { noteName } from '../scope';

const days = (n: number) => `${String(n)} ${n === 1 ? 'day' : 'days'}`;
const years = (n: number) => (n === 1 ? 'one year ago' : `${String(n)} years ago`);

/** The few words over the card. */
export function reasonTitle(reason: Reason): string {
  switch (reason.kind) {
    case 'snoozed':
      return 'Back from snooze';
    case 'on-this-day':
      return 'On this day';
    case 'ends-soon':
      return 'Ends soon';
    case 'endorsed':
      return 'Endorsed lately';
    case 'linked':
      return 'Linked from recent work';
    case 'same-source':
      return 'Its source came up again';
    case 'in-force':
      return 'Still in effect';
  }
}

/** Why the line matters today, in one sentence. */
export function reasonText(reason: Reason, original: Original): string {
  switch (reason.kind) {
    case 'snoozed':
      return `You asked to see it again from ${reason.since}.`;
    case 'on-this-day': {
      const said = original.kind === 'observed' ? 'It was said or observed' : 'It was written down';
      return reason.leap
        ? `${said} on 29 February, ${years(reason.years)}. This year has no 29 February, so it comes up on the 28th.`
        : `${said} on this day, ${years(reason.years)}.`;
    }
    case 'ends-soon':
      return reason.days === 1
        ? `It applies for the last time today: it ends on ${reason.on}.`
        : `It applies for ${days(reason.days)} more: it ends on ${reason.on}.`;
    case 'endorsed':
      return `A line of “${titleOf(reason.by)}” endorsed it on ${reason.by.written}.`;
    case 'linked':
      return `A line of “${titleOf(reason.by)}”, written down on ${reason.by.written}, links to this note.`;
    case 'same-source':
      return `A line of “${titleOf(reason.by)}”, written down on ${reason.by.written}, cites the same source, “${reason.source}”.`;
    case 'in-force':
      return `It has applied since ${reason.since}, for ${days(reason.days)}. No line you can read replaces it.`;
  }
}

function titleOf(by: { title: string; note: string }): string {
  return by.title || noteName(by.note);
}

/** When the line is from: the date as the note gives it, which date it is, and how long ago. */
export function originalText(original: Original, day: string): string {
  const what = original.kind === 'observed' ? 'Said or observed' : 'Written down';
  return `${what} ${original.date}, ${agoText(original.date, day)}`;
}
