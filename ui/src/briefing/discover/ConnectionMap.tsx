// The way from one line to the other on a small map of the vault, in the card itself. The
// journey (`../../atlas/discovery`) moves the map, tells each step and gives the focus back.
// The map only follows it: it takes no drag and no wheel, so the page scrolls over it.

import {
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type RefObject,
} from 'react';

import type { Loc } from '../../api/generated';
import { fitBounds, worldToScreen, type Camera, type Viewport } from '../../atlas/camera';
import { Journey, mapOf, type CameraPort } from '../../atlas/discovery';
import { buildScene, buildWorld, type Scene } from '../../atlas/model';
import type { Connection } from './connection';

const FIRST_SIZE: Viewport = { width: 640, height: 440 };

interface MapCamera extends CameraPort {
  watch: (changed: () => void) => () => void;
}

function cameraOn(start: Camera): MapCamera {
  let camera = start;
  const watchers = new Set<() => void>();
  return {
    read: () => camera,
    move: (next) => {
      camera = next;
      for (const changed of watchers) changed();
    },
    // Nobody but the journey moves this map.
    subscribe: () => () => undefined,
    watch: (changed) => {
      watchers.add(changed);
      return () => {
        watchers.delete(changed);
      };
    },
  };
}

/** Decorative: the journey's panel says in words all that is shown here. */
function Ground({ scene, camera }: { scene: Scene; camera: MapCamera }) {
  const svg = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState(FIRST_SIZE);
  const at = useSyncExternalStore(camera.watch, camera.read);
  useLayoutEffect(() => {
    const node = svg.current;
    if (!node || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      setSize({ width: node.clientWidth, height: node.clientHeight });
    });
    observer.observe(node);
    return () => {
      observer.disconnect();
    };
  }, []);
  const origin = worldToScreen(at, size, 0, 0);
  return (
    <svg ref={svg} aria-hidden="true" className="absolute inset-0 size-full bg-sea">
      <g transform={`translate(${origin.x} ${origin.y}) scale(${at.zoom})`}>
        {scene.world.islands.map((island) => (
          <polygon
            key={island.id}
            points={island.coast.map(([x, y]) => `${x},${y}`).join(' ')}
            className="fill-land stroke-coast"
            vectorEffect="non-scaling-stroke"
          />
        ))}
        {[...scene.vaults.values()].flatMap(({ shelf }) =>
          shelf.map((cell) => (
            <rect
              key={cell.path}
              x={cell.x}
              y={cell.y}
              width={cell.w}
              height={cell.h}
              className="fill-surface stroke-edge-citation"
              vectorEffect="non-scaling-stroke"
            />
          )),
        )}
        {[...scene.notes.values()].map((note) => (
          <circle
            key={note.key}
            cx={note.x}
            cy={note.y}
            r={note.r}
            className="fill-surface stroke-coast"
            vectorEffect="non-scaling-stroke"
          />
        ))}
      </g>
    </svg>
  );
}

export function ConnectionMap({
  connection,
  readable,
  returnFocus,
  onInspect,
  onDismiss,
  onReview,
  onExit,
}: {
  connection: Connection;
  readable: readonly string[];
  returnFocus: RefObject<HTMLElement | null>;
  onInspect: (loc: Loc) => void;
  onDismiss: () => void;
  onReview: () => void;
  onExit: () => void;
}) {
  const { vault, checksums, suggestion } = connection;
  const box = useRef<HTMLDivElement>(null);
  const scene = useMemo(() => {
    const notes = vault.folders.reduce((sum, folder) => sum + folder.notes.length, 0);
    return buildScene(buildWorld([{ id: vault.id, notes }], []), [vault]);
  }, [vault]);
  const map = useMemo(() => mapOf(scene), [scene]);
  const access = useMemo(() => ({ vaults: new Set(readable), checksums }), [readable, checksums]);
  const [camera] = useState(() => cameraOn(fitBounds(scene.world.bounds, FIRST_SIZE)));
  // The focus goes to the journey's heading without a scroll: bring the box to it.
  useLayoutEffect(() => {
    box.current?.scrollIntoView({ block: 'nearest' });
  }, []);
  return (
    <div
      ref={box}
      className="relative h-144 overflow-hidden rounded-lg border border-line bg-sea"
      data-discover-journey
    >
      <Ground scene={scene} camera={camera} />
      <Journey
        suggestion={suggestion}
        access={access}
        map={map}
        camera={camera}
        returnFocus={returnFocus}
        onInspect={onInspect}
        onDismiss={onDismiss}
        onReview={onReview}
        onExit={onExit}
      />
    </div>
  );
}
