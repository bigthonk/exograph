// Every state of a journey on a small map of its own, with invented notes. Drag the map
// or turn the wheel over it to interrupt.

import { useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';

import { Button } from '../../../components/Button';
import { fitBounds, panBy, zoomAt, worldToScreen, type Camera } from '../../camera';
import { Journey, JourneyText, type Access, type Suggestion } from '../index';
import { cameraStore, type CameraStore } from './camera-store';
import {
  access,
  afterEdit,
  linked,
  long,
  map,
  mixed,
  noPath,
  scene,
  throughHidden,
} from './testing';

const CASES: ReadonlyArray<{ name: string; suggestion: Suggestion; access: Access }> = [
  { name: 'Links and a gap', suggestion: mixed, access },
  { name: 'Every link stated', suggestion: linked, access },
  { name: 'No path', suggestion: noPath, access },
  { name: 'Long path', suggestion: long, access },
  { name: 'Hidden note between', suggestion: throughHidden, access },
  { name: 'Source changed', suggestion: { ...mixed, id: 'changed' }, access: afterEdit },
  {
    name: 'Idea out of reach',
    suggestion: { ...mixed, id: 'gone' },
    access: { vaults: new Set() },
  },
];

/** Stands in for the atlas canvas: land, notes, sources and repositories, by the same camera. */
function SmallMap({ store }: { store: CameraStore }) {
  const svg = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState({ width: 640, height: 440 });
  const camera = useSyncExternalStore(store.watch, store.read);
  useLayoutEffect(() => {
    const node = svg.current;
    if (!node) return;
    const observer = new ResizeObserver(() => {
      const { width, height } = node.getBoundingClientRect();
      setSize({ width, height });
    });
    observer.observe(node);
    return () => {
      observer.disconnect();
    };
  }, []);
  const at = (x: number, y: number) => worldToScreen(camera, size, x, y);
  return (
    <svg
      ref={svg}
      aria-hidden="true"
      data-testid="small-map"
      className="absolute inset-0 size-full cursor-grab touch-none bg-sea"
      onPointerMove={(event) => {
        if (event.buttons === 1) store.drag(panBy(camera, event.movementX, event.movementY));
      }}
      onWheel={(event) => {
        store.drag(zoomAt(camera, size, event.deltaY < 0 ? 1.1 : 1 / 1.1));
      }}
    >
      {scene.world.islands.map((island) => (
        <polygon
          key={island.id}
          points={island.coast.map(([x, y]) => Object.values(at(x, y)).join()).join(' ')}
          className="fill-land stroke-coast"
        />
      ))}
      {[...scene.vaults.values()].flatMap(({ shelf }) =>
        shelf.map((cell) => {
          const { x, y } = at(cell.x, cell.y);
          return (
            <rect
              key={cell.path}
              x={x}
              y={y}
              width={cell.w * camera.zoom}
              height={cell.h * camera.zoom}
              className="fill-surface stroke-edge-citation"
            />
          );
        }),
      )}
      {scene.world.reefs.map((reef) => {
        const { x, y } = at(reef.x, reef.y);
        const r = reef.r * camera.zoom;
        return (
          <circle key={reef.repo} cx={x} cy={y} r={r} className="fill-surface stroke-edge-anchor" />
        );
      })}
      {[...scene.notes.values()].map((note) => {
        const { x, y } = at(note.x, note.y);
        return (
          <circle
            key={note.key}
            cx={x}
            cy={y}
            r={note.r * camera.zoom}
            className="fill-surface stroke-coast"
          />
        );
      })}
    </svg>
  );
}

function firstCamera(): Camera {
  const fitted = fitBounds(map.bounds, { width: 640, height: 440 });
  return { ...fitted, x: fitted.x + 80, zoom: fitted.zoom * 1.7 };
}

export function Example() {
  const [store] = useState(() => cameraStore(firstCamera()));
  const [open, setOpen] = useState<(typeof CASES)[number] | null>(null);
  const [text, setText] = useState(false);
  const [log, setLog] = useState('Nothing chosen yet');
  const actions = {
    onInspect: (loc: object) => {
      setLog(`inspect ${JSON.stringify(loc)}`);
    },
    onDismiss: (id: string) => {
      setLog(`dismiss ${id}`);
    },
    onReview: ({ id }: Suggestion) => {
      setLog(`review ${id}`);
    },
  };
  return (
    <main className="flex h-screen flex-col gap-3 bg-bg p-4 text-fg">
      <h1 className="text-xl">A journey between two ideas</h1>
      <div className="flex flex-wrap items-center gap-2">
        {CASES.map((item) => (
          <Button
            key={item.name}
            onClick={() => {
              setOpen(item);
            }}
          >
            {item.name}
          </Button>
        ))}
        <label className="flex items-center gap-1 text-sm">
          <input
            type="checkbox"
            checked={text}
            onChange={(event) => {
              setText(event.target.checked);
            }}
          />
          As text only
        </label>
      </div>
      <p className="truncate font-mono text-mono text-fg-muted" data-testid="log">
        {log}
      </p>
      {text && open ? (
        <div className="max-w-screen-sm overflow-y-auto rounded-lg border border-line bg-surface p-4">
          <JourneyText suggestion={open.suggestion} access={open.access} {...actions} />
        </div>
      ) : (
        <div className="relative min-h-0 flex-1 overflow-hidden rounded-lg border border-line">
          <SmallMap store={store} />
          {open ? (
            <Journey
              suggestion={open.suggestion}
              access={open.access}
              map={map}
              camera={store}
              onExit={() => {
                setOpen(null);
              }}
              {...actions}
            />
          ) : null}
        </div>
      )}
    </main>
  );
}
