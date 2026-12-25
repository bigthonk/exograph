// The idle layer as a component, to be mounted straight after the map's canvas in the same
// box. It is off unless the page turns it on, takes no pointer, and says nothing to
// assistive technology, as the map's canvas.

import { useImperativeHandle, useLayoutEffect, useRef, type Ref } from 'react';

import { AmbientLayer, type AmbientInputs } from './layer';

export interface AmbientHandle {
  /**
   * Something happened that the layer cannot hear for itself: the map is still when this
   * returns. The page must call it from the map's `onCamera`, before the engine moves, and
   * for each call the live stream delivers, a search or a read as much as a write, before
   * it applies any filter: the live bus carries only what the trace drawer lets through.
   */
  activity: () => void;
}

export interface AmbientProps extends AmbientInputs {
  /** Null while the layer is off. */
  ref?: Ref<AmbientHandle>;
  /** The person's choice; off unless they made it. */
  enabled: boolean;
  /** The page is being made into a picture or a file, which holds the still map alone. */
  exporting?: boolean;
}

export function AmbientCanvas({ enabled, exporting = false, ...inputs }: AmbientProps) {
  return enabled && !exporting ? <Layer {...inputs} /> : null;
}

function Layer({ ref, ...inputs }: AmbientInputs & { ref?: Ref<AmbientHandle> | undefined }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const layer = useRef<AmbientLayer | null>(null);
  const latest = useRef(inputs);

  // Before the browser paints, so a new selection is never shown with the layer over it.
  useLayoutEffect(() => {
    latest.current = inputs;
    layer.current?.update(inputs);
  });
  useLayoutEffect(() => {
    if (!canvasRef.current) return;
    const created = new AmbientLayer(canvasRef.current, latest.current);
    layer.current = created;
    return () => {
      created.dispose();
      layer.current = null;
    };
  }, []);
  useImperativeHandle(ref, () => ({ activity: () => layer.current?.poke() }), []);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      data-testid="atlas-ambient"
      className="pointer-events-none absolute top-0 left-0"
    />
  );
}
