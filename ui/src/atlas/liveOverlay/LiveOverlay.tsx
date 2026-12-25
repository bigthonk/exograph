// Live on the Atlas (issue #698): who was seen where, what each call did, and which claim
// a write reinforced, told as one story over the frame's one live stream. Mounted only
// while Live is on, so turning it off ends every subscription, lookup, timer and frame.

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  useSyncExternalStore,
} from 'react';

import { useApi, useReadySession } from '../../app/session-context';
import { subscribeLiveState, useLiveState } from '../../live/state';
import { useTheme } from '../../theme/theme-context';
import { useAtlasFiring } from '../firing';
import { noteKey } from '../layout';
import type { Filters, Scene } from '../model';
import { useAgentPresence, type AgentTarget, type PresenceScope } from '../presence';
import {
  browserClock,
  linkedBy,
  sceneProject,
  TrailOverlay,
  useTrails,
  type MapCamera,
  type Project,
  type TrailStep,
} from '../trails';
import { Markers } from './Markers';
import { Panel } from './Panel';
import { standing, type LiveStory } from './story';
import { useReinforcement } from './useReinforcement';

/** How long the marks of a replay's last call stay: as long as the longest trail. */
export const REPLAY_TAIL_MS = 6_500;

const NO_STEPS: readonly TrailStep[] = [];

export interface LiveOverlayProps {
  /** Shared with the engine, which says through it what growth draws (`story.grew`). */
  story: LiveStory;
  scene: Scene;
  filters: Filters;
  focusedVault: string | null;
  asOf: string | null;
  /** The engine's camera, read on each frame. */
  camera: MapCamera & { revealNote: (key: string) => void; revealVault: (id: string) => void };
  /** Something lies over the map: nothing is drawn, and nothing is missed in the words. */
  covered: boolean;
}

export function LiveOverlay(props: LiveOverlayProps) {
  const { story, scene, filters, focusedVault, asOf, camera, covered } = props;
  const api = useApi();
  const { caller } = useReadySession();
  const { reducedMotion } = useTheme();
  const { status, session, showOwn, replaying } = useLiveState();
  const [ending, setEnding] = useState(false);
  const viewer = useMemo(
    () => (caller.chain.length > 0 ? caller.chain : [caller.actor]),
    [caller.chain, caller.actor],
  );

  // What the viewer reads, as the map has it now. A vault that leaves it takes along what
  // was shown of it.
  const readable = JSON.stringify([
    [...scene.world.byId.keys()].sort(),
    [...scene.world.reefByRepo.keys()].sort(),
  ]);
  const filter = JSON.stringify([session, showOwn]);
  const scope = useMemo<PresenceScope>(() => {
    const [vaults, repos] = (JSON.parse(readable) as string[][]).map((ids) => new Set(ids));
    const [chosen] = JSON.parse(filter) as [string | null];
    return {
      allows: (_chain, of) => chosen === null || of === chosen,
      visible: ({ vault, repo }) =>
        (vault === undefined || !!vaults?.has(vault)) && (repo === undefined || !!repos?.has(repo)),
    };
  }, [readable, filter]);

  const trails = useTrails(true, api);
  const rows = useAgentPresence(status, scope);
  // The past does not change: a claim is reinforced now.
  const isLate = useCallback((time: string, wall: number) => story.isLate(time, wall), [story]);
  const { claims, newest, isOwnRead } = useReinforcement(
    asOf === null,
    api,
    viewer,
    filter,
    isLate,
  );
  const { clear } = trails;

  useEffect(() => {
    let timer = 0;
    // In the turn of the change: what is cleared is what came before it.
    const stop = subscribeLiveState((now, before) => {
      if (now.session !== before.session || now.showOwn !== before.showOwn) clear();
      if (now.stopped !== before.stopped) clear('replay');
      if (now.replaying === before.replaying) return;
      window.clearTimeout(timer);
      // A replay that was stopped has left no marks to wait for.
      const ends = !now.replaying && now.stopped === before.stopped;
      setEnding(ends);
      if (!ends) return;
      timer = window.setTimeout(() => {
        setEnding(false);
      }, REPLAY_TAIL_MS);
    });
    return () => {
      stop();
      window.clearTimeout(timer);
    };
  }, [clear]);

  const project = useMemo<Project>(
    () => sceneProject(scene, camera, filters, focusedVault),
    [scene, camera, filters, focusedVault],
  );
  const atVault = useCallback<Project>(
    (place) => project(standing(place, scene)),
    [project, scene],
  );
  const linked = useMemo(() => linkedBy(scene.edges, asOf), [scene, asOf]);
  const steps = useMemo(
    () => trails.steps.filter((step) => !isOwnRead(step)),
    [trails.steps, isOwnRead],
  );

  const replay = replaying ? 'playing' : ending ? 'ending' : 'none';
  const drawn = useSyncExternalStore(story.subscribe, story.playing);
  // Before the engine takes the same scene (a child's effects run first), so that growth
  // hears which links the evidence has drawn.
  useLayoutEffect(() => {
    story.follow(steps, { scene, project, replay }, browserClock.now(), Date.now());
  }, [story, steps, scene, project, replay]);

  useLayoutEffect(
    () => () => {
      story.reset();
    },
    [story],
  );

  const { focus } = useAtlasFiring();
  const onFollow = ({ target }: AgentTarget) => {
    const place = standing(target, scene);
    if (place.repo !== undefined) focus([{ repo: place.repo }]);
    else if (place.vault !== undefined && place.note !== undefined) {
      const key = noteKey(place.vault, place.note);
      if (scene.notes.has(key)) camera.revealNote(key);
      else camera.revealVault(place.vault);
    } else if (place.vault !== undefined) camera.revealVault(place.vault);
  };

  const shownClaims = claims.filter(({ vaults }) =>
    [...vaults].every((vault) => scene.world.byId.has(vault)),
  );
  const news = shownClaims.find(({ id }) => id === newest);
  const played = replaying || drawn.some(({ source }) => source === 'replay');
  return (
    <div hidden={covered} data-testid="live-overlay">
      <TrailOverlay
        steps={covered ? NO_STEPS : drawn}
        project={project}
        linked={linked}
        still={reducedMotion}
      />
      <div hidden={played}>
        <Markers rows={rows} claim={news} project={atVault} hidden={covered || played} />
      </div>
      {/* As wide as the map: on a narrow one the panel leaves the top row to growth's label. */}
      <div className="@container pointer-events-none absolute inset-0">
        <Panel
          status={status}
          replay={played}
          rows={rows}
          onFollow={onFollow}
          claims={shownClaims}
          news={news?.id}
          steps={steps}
          project={project}
          linked={linked}
          onClear={() => {
            clear();
          }}
        />
      </div>
    </div>
  );
}
