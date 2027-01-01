// The drawn map (design spec 8.1). It is decorative to assistive technology
// (aria-hidden, not a tab stop): the tree "Vaults you can read" carries every name and
// every keyboard path, and this canvas draws the tree's focus as a ring. The engine
// (engine.ts) owns the camera and the frame loop; this component only mounts it.

import { useState, useEffect, useImperativeHandle, useLayoutEffect, useRef, type Ref } from 'react';

import { AmbientCanvas, engineView, type AmbientHandle } from './ambient';
import { useLiveState } from '../live/state';
import { subscribeActivity } from './presentation/stream';
import { SelectionGraph } from './SelectionGraph';
import { AtlasEngine, type EngineInputs } from './engine';
import type { ShelfCell } from './layout';
import { LiveOverlay, LiveStory } from './liveOverlay';

export type { ViewInfo } from './engine';

export interface AtlasCanvasHandle {
  dismissGraph?: (done: () => void) => boolean;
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

/** Where everything is until there is an engine to ask. */
const OFF_MAP = { x: -10_000, y: -10_000 };

export function AtlasCanvas({
  ref,
  live = false,
  idleMotion = false,
  displayOpen = false,
  ...inputs
}: EngineInputs & {
  ref?: Ref<AtlasCanvasHandle>;
  /** Tell over the map what each live call does (liveOverlay/). */
  live?: boolean;
  idleMotion?: boolean;
  displayOpen?: boolean;
}) {
  const ambient = useRef<AmbientHandle>(null);
  const { replaying } = useLiveState();
  useLayoutEffect(() => {
    if (idleMotion) return subscribeActivity(() => ambient.current?.activity());
  }, [idleMotion]);
  const [traceOnly, setTraceOnly] = useState(false);
  const [legend, setLegend] = useState(false);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const engine = useRef<AtlasEngine | null>(null);
  const latest = useRef(inputs);
  const [story] = useState(() => new LiveStory());
  const [camera] = useState(() => ({
    project: (point: { x: number; y: number }) => engine.current?.project(point) ?? OFF_MAP,
    get zoom() {
      return engine.current?.zoom ?? 1;
    },
    revealNote: (key: string) => engine.current?.revealNote(key),
    revealVault: (id: string) => engine.current?.revealVault(id),
  }));
  const [previousSelection, setPreviousSelection] = useState(inputs.selected);
  const [detail, setDetail] = useState<string | null>(null);
  const dismiss = useRef<((done: () => void) => void) | null>(null);
  const [origins, setOrigins] = useState<Map<string, { x: number; y: number }> | null>(null);
  const choose = (key: string | null) => {
    if (key && !detail) {
      setOrigins(null);
      engine.current?.rememberView();
    }
    setDetail(key);
    inputs.onSelectNote(key);
  };
  const selected = detail && inputs.selected ? inputs.scene.notes.get(inputs.selected) : null;
  if (previousSelection !== inputs.selected) {
    setPreviousSelection(inputs.selected);
    if (detail && detail !== inputs.selected) setDetail(null);
  }
  useLayoutEffect(() => {
    if (!detail) engine.current?.restoreView();
  }, [detail]);
  const close = () => {
    inputs.onSelectNote(null);
  };

  // A resize callback must see the new selection when the panel takes its width.
  useLayoutEffect(() => {
    latest.current = {
      ...inputs,
      ...(selected ? { selected: null, treeFocus: null, neighbourhood: null, extraEdges: [] } : {}),
      traceOnly,
      onCamera: (camera) => {
        ambient.current?.activity();
        inputs.onCamera?.(camera);
      },
      onSelectNote: choose,
      ...(live ? { onGrowth: story.grew } : {}),
    };
    engine.current?.update(latest.current);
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
      dismissGraph: (done) => {
        if (!dismiss.current) return false;
        dismiss.current(done);
        return true;
      },
      fit: () => engine.current?.fit(),
      zoomBy: (factor) => engine.current?.zoomBy(factor),
      pan: (dx, dy) => engine.current?.pan(dx, dy),
      revealNote: (key) => {
        if (!dismiss.current) engine.current?.revealNote(key);
      },
      revealVault: (id) => engine.current?.revealVault(id),
      frameNotes: (keys) => engine.current?.frameNotes(keys),
      showNotes: (keys, cell, inset) => engine.current?.showNotes(keys, cell, inset),
      frameVault: (id) => engine.current?.frameVault(id),
      frameFolder: (vault, folder) => engine.current?.frameFolder(vault, folder),
    }),
    [],
  );

  return (
    <div ref={boxRef} className="absolute inset-0 overflow-hidden bg-map">
      <canvas
        ref={canvasRef}
        aria-hidden="true"
        data-testid="atlas-canvas"
        className="block cursor-grab touch-none select-none"
      />
      <AmbientCanvas
        {...inputs}
        ref={ambient}
        enabled={idleMotion}
        replaying={replaying}
        view={() => engineView(engine.current, canvasRef.current)}
      />
      {live && (
        <LiveOverlay
          story={story}
          scene={inputs.scene}
          filters={inputs.filters}
          focusedVault={inputs.focusedVault}
          asOf={inputs.asOf}
          camera={camera}
          covered={!!selected || displayOpen}
        />
      )}
      <div
        hidden={!!selected}
        className="absolute right-3 bottom-3 flex items-center gap-1 rounded-full border border-map-line bg-map px-2 py-1 text-xs text-map-ink"
      >
        <button
          type="button"
          className="rounded-full px-2 py-1 hover:bg-map-ink/10"
          aria-pressed={traceOnly}
          onClick={() => setTraceOnly((v) => !v)}
          title="Switch between the network and only the links you focus on"
        >
          {traceOnly ? 'Focus only' : 'Network'} ⇄
        </button>
        <button
          type="button"
          className="rounded-full px-2 py-1 hover:bg-map-ink/10"
          aria-expanded={legend}
          onClick={() => setLegend((v) => !v)}
        >
          Key
        </button>
        {inputs.selected && !selected && (
          <button type="button" className="px-2" onClick={() => choose(inputs.selected)}>
            Subgraph
          </button>
        )}
        {legend && (
          <div className="absolute right-0 bottom-10 w-60 rounded-lg border border-map-line bg-map p-4 text-left leading-relaxed shadow-sm">
            <p>● &nbsp; Note with observations</p>
            <p>○ &nbsp; No observations shown</p>
            <p>◎ &nbsp; Selected or hovered note</p>
            <p>··· &nbsp; Project name match</p>
            <p className="mt-2 border-t border-map-line pt-2 leading-normal">
              Hover a note to trace its links. Select it to read the evidence.
            </p>
          </div>
        )}
      </div>
      {selected && (
        <SelectionGraph
          key={selected.key}
          center={selected}
          input={inputs}
          close={close}
          dismissRef={dismiss}
          project={(note) => engine.current?.project(note)}
          origins={origins}
          choose={(id, points) => {
            setOrigins(points);
            choose(id);
          }}
        />
      )}
    </div>
  );
}
