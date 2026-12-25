import type { Camera } from '../../camera';
import type { CameraPort } from '../types';

export interface CameraStore extends CameraPort {
  /** The person pans or zooms. */
  drag: (camera: Camera) => void;
  /** Calls back after every change, whoever made it. */
  watch: (changed: () => void) => () => void;
}

/** A camera on its own: what a map's engine has to offer for a journey to borrow it. */
export function cameraStore(start: Camera): CameraStore {
  let camera = start;
  const moved = new Set<(camera: Camera) => void>();
  const changed = new Set<() => void>();
  const listen = <T>(to: Set<T>, listener: T) => {
    to.add(listener);
    return () => {
      to.delete(listener);
    };
  };
  const show = (next: Camera) => {
    camera = next;
    for (const listener of changed) listener();
  };
  return {
    read: () => camera,
    move: show,
    drag: (next) => {
      show(next);
      for (const listener of moved) listener(next);
    },
    subscribe: (listener) => listen(moved, listener),
    watch: (listener) => listen(changed, listener),
  };
}
