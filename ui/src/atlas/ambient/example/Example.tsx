// The example's map and its switch: how a page mounts the idle layer (main.tsx says what the
// address can ask for).

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { AtlasEngine, type EngineInputs } from '../../engine';
import { AmbientCanvas, breathOf, engineView, fitCanvas, paintBreath } from '..';
import { ambientScene, restingInputs } from '../fixture';

const params = new URLSearchParams(window.location.search);
const number = (name: string) => {
  const value = params.get(name);
  return value === null || !Number.isFinite(Number(value)) ? null : Number(value);
};
const at = number('at');
const zoom = number('zoom');
const scene = ambientScene(
  number('vaults') === 3 ? ['org', 'team/platform', 'person/alice'] : ['org'],
);
const resting = restingInputs(scene);
const ignore = () => undefined;

export function Example() {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<HTMLCanvasElement>(null);
  const still = useRef<HTMLCanvasElement>(null);
  const engine = useRef<AtlasEngine | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [enabled, setEnabled] = useState(false);

  const inputs = useMemo(() => ({ ...resting, selected }), [selected]);
  const mapInputs = useMemo<EngineInputs>(
    () => ({
      ...inputs,
      completeVaults: new Set(scene.vaults.keys()),
      lineMarks: null,
      counts: new Map(scene.world.islands.map((i) => [i.id, i.count])),
      onSelectNote: setSelected,
      onFocusVault: ignore,
      onFocusNote: ignore,
      onOpenNote: ignore,
      onView: ignore,
    }),
    [inputs],
  );
  const latest = useRef(mapInputs);
  useLayoutEffect(() => {
    latest.current = mapInputs;
    engine.current?.update(mapInputs);
  }, [mapInputs]);
  useEffect(() => {
    if (!map.current || !box.current) return;
    const created = new AtlasEngine(map.current, box.current, latest.current);
    engine.current = created;
    if (zoom !== null) created.zoomBy(zoom / created.zoom);
    if (at !== null && still.current) {
      const view = engineView(created, map.current);
      const breath = view && breathOf(resting, view);
      const ctx = view && fitCanvas(still.current, view);
      if (breath && ctx) paintBreath(ctx, breath, at);
    }
    return () => {
      created.dispose();
      engine.current = null;
    };
  }, []);

  return (
    <main className="fixed inset-0 flex flex-col bg-bg text-fg">
      <h1 className="sr-only">Atlas idle motion</h1>
      <div className="flex items-center gap-4 border-b border-line px-4 py-2 text-sm">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={enabled}
            disabled={at !== null}
            onChange={(event) => {
              setEnabled(event.target.checked);
            }}
          />
          Idle motion
        </label>
        <output>
          {selected === null ? 'No note selected' : scene.notes.get(selected)?.note.title}
        </output>
      </div>
      <div ref={box} className="relative min-h-0 flex-1 overflow-hidden">
        <canvas
          ref={map}
          aria-hidden="true"
          data-testid="atlas-canvas"
          className="block cursor-grab touch-none select-none"
        />
        {at === null ? (
          <AmbientCanvas
            {...inputs}
            enabled={enabled}
            view={() => engineView(engine.current, map.current)}
          />
        ) : (
          <canvas
            ref={still}
            aria-hidden="true"
            className="pointer-events-none absolute top-0 left-0"
          />
        )}
      </div>
    </main>
  );
}
