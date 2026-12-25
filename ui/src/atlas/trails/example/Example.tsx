// The example page: the invented session on an invented map, through the same live bus the
// app has. Nothing here calls a server.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { Button } from '../../../components/Button';
import { publishLiveEvent } from '../../../live/bus';
import { useTheme } from '../../../theme/theme-context';
import { TrailOverlay, TrailText, useTrails } from '..';
import { evidenceClient, linkedOnMap, MAP, projectOnMap, SESSION } from './session';

const STEP_MS = 900;

export function Example() {
  const { reducedMotion, setMotion } = useTheme();
  const { steps, clear } = useTrails(true, evidenceClient);
  const [camera, setCamera] = useState({ x: 0, y: 0, zoom: 1 });
  const project = useMemo(() => projectOnMap(camera), [camera]);
  const timer = useRef(0);

  const play = useCallback((replayed: boolean) => {
    window.clearTimeout(timer.current);
    const next = (i: number) => {
      const event = SESSION[i];
      if (!event) return;
      publishLiveEvent(event, { replayed });
      timer.current = window.setTimeout(() => next(i + 1), STEP_MS);
    };
    next(0);
  }, []);
  const stop = useCallback(() => {
    window.clearTimeout(timer.current);
    clear();
  }, [clear]);
  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
    },
    [],
  );

  return (
    <main className="flex flex-col gap-4 p-4 text-fg">
      <h1 className="text-lg font-medium">Observed retrieval and evidence paths</h1>
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => play(false)}>Play as live</Button>
        <Button onClick={() => play(true)}>Replay</Button>
        <Button onClick={stop}>Cancel</Button>
        <Button onClick={() => setCamera((c) => ({ ...c, x: c.x + 40 }))}>Pan</Button>
        <Button onClick={() => setCamera((c) => ({ ...c, zoom: c.zoom === 1 ? 1.3 : 1 }))}>
          Zoom
        </Button>
        <Button
          aria-pressed={reducedMotion}
          onClick={() => setMotion(reducedMotion ? 'full' : 'reduce')}
        >
          Reduce motion
        </Button>
      </div>
      <div className="flex flex-wrap items-start gap-4">
        <div className="relative h-96 w-full max-w-2xl overflow-hidden rounded-lg border border-line bg-land">
          {MAP.map(({ note }) => {
            const at = project({ vault: 'team/garden', note });
            if (at.state !== 'shown') return null;
            return (
              <span
                key={note}
                className="absolute rounded-full bg-fg-subtle"
                style={{ left: at.x - at.r, top: at.y - at.r, width: at.r * 2, height: at.r * 2 }}
              />
            );
          })}
          <TrailOverlay
            steps={steps}
            project={project}
            linked={linkedOnMap}
            still={reducedMotion}
          />
        </div>
        <div className="max-w-md">
          <TrailText steps={steps} project={project} linked={linkedOnMap} onClear={() => clear()} />
        </div>
      </div>
    </main>
  );
}
