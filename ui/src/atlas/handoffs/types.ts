import type { Link, NoteLoc } from '../../api/generated';
import type { Camera, Viewport } from '../camera';
import type { GraphEdge } from '../types';

export interface ProjectedNote {
  title: string;
  loc: NoteLoc;
  /** CSS pixels relative to the map, including positions outside the viewport. */
  point: { x: number; y: number };
}

export type HandoffTransfer = {
  /** Stable for this event within this viewer's session. */
  id: string;
  author: string;
  receiver: string;
  writtenAt: string;
  source: ProjectedNote;
} & (
  | { strength: 'read'; readAt: string }
  | {
      /** Classified upstream. An evidence link alone does not establish a citation or action. */
      strength: 'citation' | 'action';
      readAt?: string | undefined;
      usedAt: string;
      destination: ProjectedNote;
      /** The existing link from the receiving note back to its source. */
      edge: Link | GraphEdge | null;
    }
);

export interface HandoffProps {
  /** Current viewer's selection. Clear on sign-out, viewer change or evidence loss. */
  transfer: HandoffTransfer | null;
  /** Recheck the viewer's current access locally on every render. */
  isReadable: (loc: NoteLoc) => boolean;
  /** Positioned container of the Atlas canvas. The explanation stays in normal flow. */
  map: HTMLElement | null;
  viewport: Viewport;
  camera: Camera;
  onOpen: (loc: NoteLoc) => void;
  onReturn: (original: Camera) => void;
}
