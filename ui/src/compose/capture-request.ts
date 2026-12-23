// Asks the frame's quick capture to open, from anywhere: the palette, a button, a view
// that shows a wrong line. CaptureHost listens while it is mounted.

import type { LinePlace } from './request';

export type CaptureRequest =
  | { mode: 'add' }
  /** `line`: the line to correct; without it, the person searches for one. */
  | { mode: 'correct'; line?: LinePlace };

const listeners = new Set<(request: CaptureRequest) => void>();

/** CaptureHost's listener; returns its removal. */
export function onCaptureRequest(listener: (request: CaptureRequest) => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Opens quick capture; false when no host is mounted. One already open keeps its draft. */
export function requestCapture(request: CaptureRequest = { mode: 'add' }): boolean {
  for (const listener of [...listeners]) listener(request);
  return listeners.size > 0;
}
