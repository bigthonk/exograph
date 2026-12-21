// Where the inspector mounts a composer (design spec 8.4). The inspector decides when
// an action is offered and builds the ComposeRequest; the composer, from the compose
// stream, owns the form, its write session and its dialog (which quiets the frame's
// keys through useOverlay), and calls onDone with the note_append answer or onCancel.

import { Composer } from '../compose';
import type { ComposerProps } from '../provenance';

export function ComposerHost(props: ComposerProps) {
  return <Composer {...props} />;
}
