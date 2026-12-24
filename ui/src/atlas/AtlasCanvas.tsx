// The drawn map (design spec 8.1). It is decorative to assistive technology
// (aria-hidden, not a tab stop): the tree "Vaults you can read" carries every name and
// every keyboard path, and this canvas draws the tree's focus as a ring. The engine
// (engine.ts) owns the camera and the frame loop; this component only mounts it.

import { useEffect, useImperativeHandle, useLayoutEffect, useRef, type Ref } from 'react';

import { AtlasEngine, type EngineInputs } from './engine';
import type { ShelfCell } from './layout';

export type { ViewInfo } from './engine';

export interface AtlasCanvasHandle {
  fit: () => void;
  zoomBy: (factor: number) => void;
  pan: (dx: number, dy: number) => void;
  revealNote: (key: string) => void;
  revealVault: (id: string) => void;
  frameNotes: (keys: Iterable<string>) => void;
  showNotes: (
    keys: Iterable<string>,
    cell: ShelfCell | null,
    inset: { left: number; bottom: number },
  ) => void;
  frameVault: (id: string) => void;
  frameFolder: (vault: string, folder: string) => void;
}

export function AtlasCanvas({ ref, ...inputs }: EngineInputs & { ref?: Ref<AtlasCanvasHandle> }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const engine = useRef<AtlasEngine | null>(null);
  const latest = useRef(inputs);

  // A resize callback must see the new selection when the panel takes its width.
  useLayoutEffect(() => {
    latest.current = inputs;
    engine.current?.update(inputs);
  });

  useEffect(() => {
    const canvas = canvasRef.current;
    const box = boxRef.current;
    if (!canvas || !box) return;
    const created = new AtlasEngine(canvas, box, latest.current);
    engine.current = created;
    return () => {
      created.dispose();
      engine.current = null;
    };
  }, []);

  useImperativeHandle(
    ref,
    () => ({
      fit: () => engine.current?.fit(),
      zoomBy: (factor) => engine.current?.zoomBy(factor),
      pan: (dx, dy) => engine.current?.pan(dx, dy),
      revealNote: (key) => engine.current?.revealNote(key),
      revealVault: (id) => engine.current?.revealVault(id),
      frameNotes: (keys) => engine.current?.frameNotes(keys),
      showNotes: (keys, cell, inset) => engine.current?.showNotes(keys, cell, inset),
      frameVault: (id) => engine.current?.frameVault(id),
      frameFolder: (vault, folder) => engine.current?.frameFolder(vault, folder),
    }),
    [],
  );

  return (
    <div ref={boxRef} className="absolute inset-0 overflow-hidden bg-sea">
      <canvas
        ref={canvasRef}
        aria-hidden="true"
        data-testid="atlas-canvas"
        className="block cursor-grab touch-none select-none"
      />
    </div>
  );
}
