// Quick capture, as the frame registers it: "Add a memory" and "Correct a memory" from
// anywhere, in ordinary words. It is the composer with a plainer face: the same draft,
// the same write session and the same one `note_append`, sent when the person saves.
//
// To register it, the frame mounts `<CaptureHost />` once, beside `<LiveHost />`, and
// lists `...CAPTURE_COMMANDS` among the palette's actions. A button, a key or another
// view then calls `requestCapture()`, with `{ mode: 'correct', line }` for a line it
// shows. The dialog itself is loaded when first asked for.

import type { Command } from '../command/types';
import { NewNoteIcon, PlusIcon } from '../components/icons';
import { requestCapture } from './capture-request';

export { CaptureHost } from './CaptureHost';
export { requestCapture, type CaptureRequest } from './capture-request';

export const CAPTURE_COMMANDS: readonly Command[] = [
  {
    id: 'capture.add',
    title: 'Add a memory',
    group: 'Actions',
    subtitle: 'Record a decision, a fact or a rule in your own words',
    keywords: ['capture', 'remember', 'save', 'decision', 'write', 'new'],
    icon: PlusIcon,
    run: () => {
      requestCapture({ mode: 'add' });
    },
  },
  {
    id: 'capture.correct',
    title: 'Correct a memory',
    group: 'Actions',
    subtitle: 'Replace something that is wrong; the earlier version is kept',
    keywords: ['capture', 'fix', 'change', 'wrong', 'edit', 'update', 'supersede'],
    icon: NewNoteIcon,
    run: () => {
      requestCapture({ mode: 'correct' });
    },
  },
];
