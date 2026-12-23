// The words for what a briefing did not read (a gap of one reading), and for what no
// briefing can tell with the API as it is (a limit). Coverage.tsx shows both.

import type { Gap, Queue } from './load';

const QUEUE_WORDS: Record<Queue, string> = {
  inference: 'unreviewed inferences',
  drift: 'drifted code anchors',
};

/** One gap, as a sentence. */
export function gapText(gap: Gap): string {
  switch (gap.kind) {
    case 'listing':
      return gap.error
        ? `The list of this project's notes stopped after ${String(gap.listed)} of ${String(gap.total)}: ${gap.error.message}`
        : `The list of this project's notes was not read to its end: ${String(gap.listed)} of ${String(gap.total)} notes were listed.`;
    case 'cut':
      return gap.what === 'listing'
        ? 'The server shortened the list of notes to its size limit, so notes may be missing from it.'
        : gap.what === 'note'
          ? `The server shortened “${gap.note ?? ''}” to its size limit, so lines of it may be missing.`
          : `The server shortened the review queue of ${QUEUE_WORDS[gap.what]} to its size limit.`;
    case 'unread':
      return gap.watched > 0
        ? `${String(gap.count)} ${gap.count === 1 ? 'note was' : 'notes were'} not read, ${String(gap.watched)} of them with decisions, replacements or questions.`
        : `${String(gap.count)} ${gap.count === 1 ? 'note was' : 'notes were'} not read. None holds a decision, a replacement or a question, but a source missing from one would not show.`;
    case 'note':
      return gap.error
        ? `“${gap.title || gap.note}” could not be read to its end: ${gap.error.message}`
        : `“${gap.title || gap.note}” is longer than a briefing reads: its later lines were not read.`;
    case 'queue': {
      const of = gap.total === null ? '' : ` of ${String(gap.total)}`;
      return gap.error
        ? `The review queue of ${QUEUE_WORDS[gap.queue]} could not be read past ${String(gap.read)}${of} items: ${gap.error.message}`
        : `Only ${String(gap.read)}${of} items of the review queue of ${QUEUE_WORDS[gap.queue]} were read. The queue has no project filter, so the rest may hold items of this project.`;
    }
  }
}

/** What the API cannot answer today, whatever was read. Each is a gap of the API, not of one reading. */
export const LIMITS: readonly string[] = [
  'Write time is known to the day, from the stamp on the line, in the server’s own time zone. Today is this browser’s day. Where the server is hosted, and its day may be behind, the window starts a day before the last visit; a server started with exograph ui is taken to share this browser’s day. A line with no stamp cannot be placed in time, and is counted below instead of being listed as new or passed over as old.',
  'No tool lists lines by when they were written: search’s since and until select by the date a line gives for itself. So the briefing reads the project’s notes and looks at each line. The exact time of a write is in the write log, which no tool returns; Activity filters by it, but lists only what agents wrote through the server.',
  'It shows the notes as they are now. A line edited since your last visit has a new id and looks new; a line deleted since has left no trace. What the notes said on an earlier day cannot be reconstructed.',
  'The review queue has no project filter. The briefing reads the queue of every vault you can read and keeps this project’s items.',
  'Stale evidence means a code anchor whose code changed, is gone or cannot be compared, or a cited source that is not in a vault you can read. A source that was edited after a line cited it is not detected.',
  'A project is a vault or one folder of it. Nothing else marks which notes belong together.',
];
